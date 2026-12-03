"""Four loan-product policies (home, education, gold/jewellery, business) and seven synthetic packs for each.

    .venv/bin/python evals/make_loan_policy_packs.py        # writes loan_tests/{policies,packs}/ and expected.json per pack

Every policy declares its own document types, form fields, facts and rules in its text (IDs AF-/RD-/EL-/VR-nn), so the
app has to work from the policy alone. Submission date for every pack: 2026-10-05. All people, companies and
documents are invented.
"""
import json
import shutil
import sys
import textwrap
from datetime import date
from pathlib import Path

import pymupdf

OUT = Path("loan_tests")
SUB = "2026-10-05"
FONT = "helv"


def fd(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d %b %Y")


# ----------------------------------------------------------------------------------------------- PDF primitives
def _pdf(dst: Path, pages: list[list[tuple[str, str, float]]]) -> None:
    doc = pymupdf.open()
    for items in pages:
        page = doc.new_page()
        y = 60
        for font, text, size in items:
            page.insert_text((57, y), text, fontsize=size, fontname=font)
            y += size + (7 if font == "hebo" else 5)
    doc.save(dst)


def doc(dst: Path, issuer: str, title: str, rows: list, footer: str = "", lines: list[str] | None = None) -> None:
    """One document: issuer, title, label/value rows (label above value; a blank value prints no value line), free lines."""
    items = [("hebo", issuer, 15), ("hebo", title, 12), ("helv", "", 6)]
    for label, value in rows:
        items.append(("helv", label, 9.5))
        if value not in (None, ""):
            items.append(("helv", str(value), 11.5))
        items.append(("helv", "", 3))
    for ln in lines or []:
        items.append(("helv", ln, 10))
    if footer:
        items.append(("helv", "", 4))
        items.append(("helv", footer, 8))
    pages, cur, h = [], [], 60
    for it in items:
        h += it[2] + 6
        if h > 790:
            pages.append(cur)
            cur, h = [], 60
        cur.append(it)
    pages.append(cur)
    _pdf(dst, pages)


def form(dst: Path, lender: str, title: str, fields: list, received: str = SUB) -> None:
    """Two-page application form. `fields` = (label, value|None); the first half sits on page 1, the rest on page 2."""
    half = (len(fields) + 1) // 2
    p1 = [("hebo", lender, 15), ("hebo", title, 12), ("helv", "Complete in block capitals. Fields marked optional are not checked.", 8.5), ("helv", "", 6)]
    p2 = [("hebo", "Section 2 (continued)", 12), ("helv", "", 6)]
    for i, (label, value) in enumerate(fields):
        tgt = p1 if i < half else p2
        tgt.append(("helv", label, 9.5))
        if value not in (None, ""):
            tgt.append(("helv", str(value), 11.5))
        tgt.append(("helv", "", 6))
    p2 += [("helv", "", 10), ("hebo", "FOR OFFICE USE ONLY", 10), ("helv", f"Received on: {fd(received)}", 10.5),
           ("helv", f"Application reference: {lender[:3].upper()}-{abs(hash(title)) % 90000 + 10000}", 9)]
    _pdf(dst, [p1, p2])


def scanned(src: Path) -> None:
    """Replace a text PDF with an image-only copy (a scan)."""
    d = pymupdf.open(src)
    out = pymupdf.open()
    for p in d:
        pix = p.get_pixmap(dpi=130, colorspace=pymupdf.csGRAY)
        np_ = out.new_page(width=p.rect.width, height=p.rect.height)
        np_.insert_image(np_.rect, stream=pix.tobytes("png"))
    d.close()
    out.save(src)


def policy_pdf(dst: Path, text: str) -> None:
    lines = []
    for raw in text.strip("\n").splitlines():
        lines += textwrap.wrap(raw, 105) or [""]
    doc_ = pymupdf.open()
    for i in range(0, len(lines), 62):
        page = doc_.new_page()
        for j, ln in enumerate(lines[i:i + 62]):   # one line at a time: nothing is silently cut off at the page edge
            page.insert_text((45, 50 + j * 12), ln, fontsize=9, fontname=FONT)
    doc_.save(dst)


# ----------------------------------------------------------------------------------------------- shared documents
def photo_id(dst: Path, name: str, dob: str, expiry: str, number: str = "NID-4471-9302") -> None:
    doc(dst, "National Identity Registry", "NATIONAL IDENTITY CARD  ·  SPECIMEN",
        [("Full name", name), ("Date of birth", fd(dob)), ("ID number", number), ("Date of expiry", fd(expiry))],
        "Issued by the National Identity Registry. Specimen card, not valid for travel.")


def utility_bill(dst: Path, name: str, address: str, bill_date: str) -> None:
    doc(dst, "Clearwave Energy", "Your energy bill",
        [("Account holder", name), ("Service address", address), ("Bill date", fd(bill_date)), ("Amount due", "$84.20")],
        "Clearwave Energy  ·  Customer care 0800 555 0142")


MONTHS = {"2026-04": "Apr", "2026-05": "May", "2026-06": "Jun", "2026-07": "Jul", "2026-08": "Aug", "2026-09": "Sep"}
LAST = {"2026-04": "30", "2026-05": "31", "2026-06": "30", "2026-07": "31", "2026-08": "31", "2026-09": "30"}


def payslip(dst: Path, employer: str, name: str, month: str, net: float) -> None:
    m, gross = MONTHS[month], net / 0.8
    doc(dst, employer, "Payslip",
        [("Employee name", name), ("Pay period", f"01 {m} 2026 – {LAST[month]} {m} 2026"),
         ("Gross pay", f"{gross:,.2f}"), ("Deductions", f"{gross - net:,.2f}"), ("Net pay", f"{net:,.2f}")],
        f"{employer}  ·  Payroll department")


def statement(dst: Path, bank: str, name: str, month: str, credits: float, source: str, returned: bool = False,
              acct_type: str = "Current account statement") -> None:
    m = MONTHS[month]
    tx = [f"02 {m}  {source}  +{credits:,.2f}", f"09 {m}  Rent / mortgage standing order  -1,150.00", f"16 {m}  Card purchase  -86.40"]
    if returned:
        tx.append(f"21 {m}  Direct debit RETURNED: insufficient funds  -150.00")
    doc(dst, bank, acct_type,
        [("Account holder", name), ("Account number", "20-48-117 5530 2210"), ("Statement period", f"01 {m} 2026 – {LAST[month]} {m} 2026"),
         ("Opening balance", "2,310.55"), ("Total credits", f"{credits:,.2f}"), ("Closing balance", f"{2310.55 + credits - 1236.40:,.2f}")],
        lines=["Transactions", *tx], footer=f"{bank}  ·  Statement page 1 of 1")


# ----------------------------------------------------------------------------------------------- pack plumbing
class Pack:
    def __init__(self, loan: str, name: str, about: str, expect: dict):
        self.dir = OUT / "packs" / loan / name
        self.exp_file = OUT / "expected" / loan / f"{name}.json"
        shutil.rmtree(self.dir, ignore_errors=True)
        self.dir.mkdir(parents=True)
        self.meta = {"pack": name, "loan": loan, "about": about, "expected": expect}

    def path(self, f: str) -> Path:
        return self.dir / f

    def save(self) -> None:
        self.exp_file.parent.mkdir(parents=True, exist_ok=True)
        self.exp_file.write_text(json.dumps(self.meta, indent=1))


def exp(rd: dict | None = None, rules: dict | None = None, form_complete: bool = True, not_relevant: int | None = None) -> dict:
    return {"form_complete": form_complete, "rd": rd or {}, "rules": rules or {}, "not_relevant": not_relevant}


PASS = "satisfied"
FAIL = "not_satisfied"
REV = "needs_review"
P, M, OOD, NR = "present", "missing", "out_of_date", "not_required"

# ================================================================================================= HOME LOAN
HOME_POLICY = """
Redwood Bank · Home Loan Credit Policy
Version 1.0 · Effective 01 Sep 2026

1. Purpose and scope
This policy sets out the checks completed before an application for a residential home purchase loan goes to credit review. It
applies to salaried applicants buying a property in their own name. It does not make the credit decision; that is made by an
authorised underwriter.

2. Definitions
Submission date: the date in the "Received on" box, under For office use only, on page 2 of the application form. Every date and
period in this policy is measured from it.
Required months: the 3 calendar months before the month of the submission date. For a submission in October 2026 these are July,
August and September 2026.
Age: completed years on a given date.
Average net monthly pay: the average of the net pay on the payslips for the required months.
Valued amount: the market value stated on the property valuation report.
Matching names: names match if they are the same, ignoring capitalisation and extra spaces.

3. Document types this policy recognises
application_form: the lender's 2-page home loan application form. Its date is the submission date.
photo_id: a national identity card. Its date is the expiry date.
proof_of_address: a utility bill or bank letter showing name and address. Its date is the bill or letter date.
payslip: a monthly payslip showing gross pay, deductions and net pay. Its period is the pay month. One is needed per month.
bank_statement: a monthly current account statement. Its period is the statement month. One is needed per month.
sale_agreement: the signed agreement to buy the property, naming the buyer, the seller, the property address and the purchase price.
Its date is the date of the agreement.
valuation_report: an independent property valuation report stating the property address and the market value. Its date is the valuation date.
title_deed: the deed or ownership record of the property being bought, naming the current owner (the seller). Its date is the date of the deed.
mortgage_insurance: a mortgage insurance certificate naming the borrower and the insured amount. Its date is the date issued.

4. Part A - Application form and documents
A1. Application form: required fields. The form is complete only if every field below is filled in.
AF-01 Full name
AF-02 Date of birth
AF-03 Current address
AF-04 Contact phone number
AF-05 Employer name
AF-06 Net monthly income after tax
AF-07 Property address
AF-08 Purchase price
AF-09 Loan amount and term in months
AF-10 Applicant signature and date

A2. Required documents
RD-01 Application form. Complete under A1.
RD-02 Photo ID. The applicant's own, and not expired on the submission date.
RD-03 Proof of address. A utility bill or bank letter in the applicant's name, dated no more than 3 months before the submission date.
RD-04 Payslips. The applicant's payslip for each of the required months.
RD-05 Bank statements. A statement for each of the required months, for the account the salary is paid into.
RD-06 Sale agreement. Names the applicant as the buyer.
RD-07 Property valuation report. Dated no more than 6 months before the submission date.
RD-08 Title deed. The deed for the property being bought. It names the seller, so it need not be in the applicant's name.
RD-09 Mortgage insurance certificate. Required only if the loan amount is more than 80% of the valued amount.

5. Part B - Eligibility, credit and verification rules
Eligibility and credit
EL-01 The applicant is at least 21 on the submission date. Evidence: photo ID.
EL-02 The applicant is no older than 70 at the end of the loan term (submission date plus the loan term). Evidence: photo ID, application form.
EL-03 The loan amount is no more than 90% of the valued amount. Evidence: application form, valuation report.
EL-04 Average net monthly pay is at least $4,000. Evidence: payslips.
EL-05 The loan amount is no more than 60 times average net monthly pay. Evidence: application form, payslips.
EL-06 No payment on the bank statements was returned or unpaid. Evidence: bank statements.
Verification
VR-01 The full name and date of birth on the form match the photo ID. Evidence: application form, photo ID.
VR-02 Declared net monthly income on the form is within 10% of average net monthly pay. Evidence: application form, payslips.
VR-03 The purchase price on the form equals the purchase price on the sale agreement. Evidence: application form, sale agreement.
VR-04 The property address on the form matches the property address on the sale agreement. Evidence: application form, sale agreement.

6. Referral
If the evidence needed for any item in Part A or Part B is missing, unreadable or contradictory, refer that item for review. Do not
assume or estimate a value. The verification rules (VR-01 to VR-04) exist to compare sources. A mismatch between sources is the
finding: the rule is not satisfied, rather than referred.
"""


def home_pack(name: str, about: str, expect: dict, *, drop=(), extra=None, **o) -> None:
    p = dict(name="Priya Nambiar", dob="1988-06-21", form_dob=None, employer="Ridgeway Logistics Pvt Ltd", pay=6200.0, income=6200.0,
             price=420000, agr_price=420000, valuation=415000, loan=330000, term=240, addr="Plot 14, Orchid Crescent, Millbrook 40172",
             agr_addr=None, id_expiry="2031-02-10", poa="2026-09-14", val_date="2026-08-18", agr_date="2026-09-02", returned=False,
             scan_id=False, blank=(), pay_name=None, agr_buyer=None, insurance=False, sep_pay=None)
    p.update(o)
    k = Pack("home", name, about, expect)
    n, lend = p["name"], "Redwood Bank"
    if "form" not in drop:
        f = [("Full name", n), ("Date of birth", fd(p["form_dob"] or p["dob"])), ("Current address", "27 Fernhill Road, Millbrook 40170"),
             ("Contact phone number", "070 5521 0834"), ("Employer name", p["employer"]), ("Net monthly income after tax", f"{p['income']:,.2f}"),
             ("Property address", p["addr"]), ("Purchase price", f"{p['price']:,.2f}"),
             ("Loan amount and term in months", f"{p['loan']:,.2f} over {p['term']} months"), ("Applicant signature", n), ("Date signed", fd("2026-10-04"))]
        f = [(a, None if a in p["blank"] else b) for a, b in f]
        form(k.path("application_form.pdf"), lend, "Home Loan Application Form (HL-APP-01)", f)
    if "id" not in drop:
        photo_id(k.path("id_card.pdf"), n, p["dob"], p["id_expiry"])
        if p["scan_id"]:
            scanned(k.path("id_card.pdf"))
    if "poa" not in drop:
        utility_bill(k.path("utility_bill.pdf"), n, "27 Fernhill Road, Millbrook 40170", p["poa"])
    for m, key in (("2026-07", "jul"), ("2026-08", "aug"), ("2026-09", "sep")):
        if f"pay_{key}" not in drop:
            who = p["pay_name"] if (p["pay_name"] and key == "sep") else n
            payslip(k.path(f"payslip_{key}.pdf"), p["employer"], who, m, p["sep_pay"] if (p["sep_pay"] and key == "sep") else p["pay"])
        if f"st_{key}" not in drop:
            statement(k.path(f"statement_{key}.pdf"), "Larkfield Bank", n, m, p["pay"], f"Salary {p['employer']}",
                      returned=p["returned"] and key == "aug")
    if "agreement" not in drop:
        doc(k.path("sale_agreement.pdf"), "Millbrook Conveyancing Partners", "Agreement for Sale of Residential Property",
            [("Buyer", p["agr_buyer"] or n), ("Seller", "Harold & Judith Penrose"), ("Property address", p["agr_addr"] or p["addr"]),
             ("Purchase price", f"{p['agr_price']:,.2f}"), ("Date of agreement", fd(p["agr_date"]))],
            "Signed by both parties. Subject to finance.")
    if "valuation" not in drop:
        doc(k.path("valuation_report.pdf"), "Stonebridge Valuers", "Residential Property Valuation Report",
            [("Property address", p["addr"]), ("Market value", f"{p['valuation']:,.2f}"), ("Valuation date", fd(p["val_date"])),
             ("Valuer", "R. Ashworth MRICS")], "Stonebridge Valuers · Approved panel valuer")
    if "title" not in drop:
        doc(k.path("title_deed.pdf"), "Millbrook Land Registry", "Title Deed / Record of Ownership",
            [("Registered owner", "Harold & Judith Penrose"), ("Property address", p["addr"]), ("Title number", "ML-0045-7721"),
             ("Date of deed", fd("2011-05-23"))], "Millbrook Land Registry")
    if p["insurance"]:
        doc(k.path("mortgage_insurance.pdf"), "Shieldline Mortgage Cover", "Mortgage Insurance Certificate",
            [("Borrower", n), ("Property address", p["addr"]), ("Insured amount", f"{p['loan'] - 0.8 * p['valuation']:,.2f}"),
             ("Date issued", fd("2026-09-28"))], "Shieldline Mortgage Cover")
    for fn in extra or []:
        fn(k)
    k.save()


def build_home() -> None:
    allp = {f"RD-0{i}": P for i in range(1, 9)} | {"RD-09": NR}
    allr = {r: PASS for r in ("EL-01", "EL-02", "EL-03", "EL-04", "EL-05", "EL-06", "VR-01", "VR-02", "VR-03", "VR-04")}
    home_pack("H1-happy-path", "Everything present and valid; loan is 79.5% of valuation so no mortgage insurance is needed.", exp(allp, allr))

    def foreign(k):
        doc(k.path("admission_letter_aldermoor.pdf"), "Aldermoor University", "Offer of Admission",
            [("Student", "Kavya Menon"), ("Course", "MSc Data Science"), ("Total course fee", "18,000.00"), ("Letter date", "20 Aug 2026")])
        doc(k.path("gold_appraisal.pdf"), "Sterling Assay House", "Jewellery Appraisal Certificate",
            [("Owner", "Arjun Thakur"), ("Purity", "22 karat"), ("Net weight", "58.0 g"), ("Market value", "3,650.00")])
    home_pack("H2-missing-and-foreign-documents", "No July payslip, no valuation report, no title deed; an education admission letter and a gold appraisal are mixed in.",
              exp({"RD-04": "incomplete", "RD-07": M, "RD-08": M}, {"EL-03": REV, "EL-04": REV}, not_relevant=2),
              drop=("pay_jul", "valuation", "title"), extra=[foreign])
    home_pack("H3-stale-and-expired", "ID expired 31 Aug 2026, utility bill dated 30 Apr 2026, valuation dated 10 Feb 2026.",
              exp({"RD-02": OOD, "RD-03": OOD, "RD-07": OOD}, {}), id_expiry="2026-08-31", poa="2026-04-30", val_date="2026-02-10")
    home_pack("H4-someone-elses-documents", "September payslip and the sale agreement belong to other people.",
              exp({"RD-04": "incomplete", "RD-06": M}, {"EL-04": REV, "EL-05": REV, "VR-02": REV, "VR-03": REV, "VR-04": REV}),
              pay_name="Rohan Kulkarni", agr_buyer="Sanjay Deshmukh")
    home_pack("H5-conflicts-and-threshold-failures", "Scanned ID with a different birth month; income and price on the form disagree with the documents; a returned payment; loan too large.",
              exp({"RD-09": P}, {"EL-03": FAIL, "EL-05": FAIL, "EL-06": FAIL, "VR-01": FAIL, "VR-02": FAIL, "VR-03": FAIL}),
              form_dob="1988-12-21", income=8000.0, price=450000, agr_price=420000, loan=400000, returned=True, scan_id=True, insurance=True)
    home_pack("H6-insurance-required-but-missing-and-form-gaps", "Loan is 86.7% of valuation so mortgage insurance is required and absent; phone number and signature date left blank on the form.",
              exp({"RD-01": "incomplete", "RD-09": M}, {}, form_complete=False), loan=360000, blank=("Contact phone number", "Date signed"))
    home_pack("H7-insurance-required-and-provided", "Loan is 86.7% of valuation and the insurance certificate is supplied: everything passes.",
              exp(allp | {"RD-09": P}, allr), loan=360000, insurance=True)


# ================================================================================================= EDUCATION LOAN
EDU_POLICY = """
Brightpath Finance · Education Loan Credit Policy
Version 2.0 · Effective 01 Sep 2026

1. Purpose and scope
This policy sets out the checks completed before an application for a study loan goes to credit review. It applies to students
admitted to a course who apply with a guarantor. It does not make the credit decision; that is made by an authorised underwriter.

2. Definitions
Submission date: the date in the "Received on" box, under For office use only, on page 2 of the application form. Every date and period
in this policy is measured from it.
Required months: the 3 calendar months before the month of the submission date. For a submission in October 2026 these are July,
August and September 2026.
Age: completed years on a given date.
Guarantor's average net monthly pay: the average of the net pay on the guarantor's payslips for the required months.
Matching names: names match if they are the same, ignoring capitalisation and extra spaces. Institution names match on the same basis.

3. Document types this policy recognises
application_form: the lender's 2-page education loan application form. Its date is the submission date.
photo_id: a national identity card. Its date is the expiry date. The student's card and the guarantor's card are both photo IDs; the
card names whose it is.
proof_of_address: a utility bill or bank letter showing name and address. Its date is the bill or letter date.
payslip: a monthly payslip. In this policy payslips are the guarantor's. Its period is the pay month. One is needed per month.
admission_letter: an offer of admission from the institution stating the student, the course and the total course fee. Its date is the letter date.
marksheet: the student's academic marksheet for the latest completed qualification, stating the overall percentage. It has no expiry.
scholarship_letter: an award letter from the institution or a sponsor stating the scholarship amount. Its date is the letter date.

4. Part A - Application form and documents
A1. Application form: required fields. The form is complete only if every field below is filled in.
AF-01 Full name of student
AF-02 Date of birth
AF-03 Current address
AF-04 Contact phone number
AF-05 Institution name
AF-06 Course start date
AF-07 Total course fee
AF-08 Loan amount requested
AF-09 Scholarship amount (enter 0 if none)
AF-10 Guarantor full name
AF-11 Applicant signature and date

A2. Required documents
RD-01 Application form. Complete under A1.
RD-02 Student's photo ID. The student's own, and not expired on the submission date.
RD-03 Proof of address. A utility bill or bank letter in the student's name, dated no more than 3 months before the submission date.
RD-04 Admission letter. The student's own, dated no more than 12 months before the submission date.
RD-05 Marksheet. The student's own marksheet for the latest completed qualification.
RD-06 Guarantor's photo ID. The guarantor's own card, not expired on the submission date. It need not be in the student's name.
RD-07 Guarantor's payslips. The guarantor's payslip for each of the required months. They need not be in the student's name.
RD-08 Scholarship letter. Required only if the scholarship amount on the form is more than 0.

5. Part B - Eligibility, credit and verification rules
Eligibility and credit
EL-01 The student is at least 18 on the submission date. Evidence: photo ID.
EL-02 The course starts no later than 12 months after the submission date. Evidence: application form.
EL-03 The loan amount is no more than 90% of the total course fee on the admission letter. Evidence: application form, admission letter.
EL-04 The guarantor's average net monthly pay is at least $3,000. Evidence: guarantor's payslips.
EL-05 The overall percentage on the marksheet is at least 60. Evidence: marksheet.
EL-06 The loan amount is no more than $40,000. Evidence: application form.
Verification
VR-01 The full name and date of birth on the form match the student's photo ID. Evidence: application form, photo ID.
VR-02 The total course fee on the form equals the total course fee on the admission letter. Evidence: application form, admission letter.
VR-03 The institution name on the form matches the institution on the admission letter. Evidence: application form, admission letter.
VR-04 The guarantor's name on the form matches the name on the guarantor's photo ID. Evidence: application form, guarantor's photo ID.

6. Referral
If the evidence needed for any item in Part A or Part B is missing, unreadable or contradictory, refer that item for review. Do not
assume or estimate a value. The verification rules (VR-01 to VR-04) exist to compare sources. A mismatch between sources is the
finding: the rule is not satisfied, rather than referred.
"""


def edu_pack(name: str, about: str, expect: dict, *, drop=(), extra=None, **o) -> None:
    p = dict(name="Kavya Menon", dob="2005-03-12", g_name="Suresh Menon", g_id_name=None, g_dob="1972-09-30", g_pay=4200.0, g_pay_name=None,
             inst="Aldermoor University", letter_inst=None, fee=18000, letter_fee=18000, loan=15000, start="2027-01-11", marks=72,
             marks_name=None, letter_date="2026-08-20", g_expiry="2030-07-19", poa="2026-09-09", id_expiry="2031-03-11", scholarship=0,
             scholarship_letter=False, blank=(), scan_id=False, form_dob=None)
    p.update(o)
    k = Pack("education", name, about, expect)
    n = p["name"]
    if "form" not in drop:
        f = [("Full name of student", n), ("Date of birth", fd(p["form_dob"] or p["dob"])), ("Current address", "9 Lindenwood Drive, Aldermoor 51209"),
             ("Contact phone number", "071 3380 2291"), ("Institution name", p["inst"]), ("Course start date", fd(p["start"])),
             ("Total course fee", f"{p['fee']:,.2f}"), ("Loan amount requested", f"{p['loan']:,.2f}"),
             ("Scholarship amount (enter 0 if none)", f"{p['scholarship']}"), ("Guarantor full name", p["g_name"]),
             ("Applicant signature", n), ("Date signed", fd("2026-10-04"))]
        f = [(a, None if a in p["blank"] else b) for a, b in f]
        form(k.path("application_form.pdf"), "Brightpath Finance", "Education Loan Application Form (EL-APP-01)", f)
    if "id" not in drop:
        photo_id(k.path("student_id.pdf"), n, p["dob"], p["id_expiry"], "NID-9035-1188")
        if p["scan_id"]:
            scanned(k.path("student_id.pdf"))
    if "poa" not in drop:
        utility_bill(k.path("utility_bill.pdf"), n, "9 Lindenwood Drive, Aldermoor 51209", p["poa"])
    if "letter" not in drop:
        doc(k.path("admission_letter.pdf"), p["letter_inst"] or p["inst"], "Offer of Admission",
            [("Student", n), ("Course", "MSc Data Science"), ("Course start date", fd(p["start"])), ("Total course fee", f"{p['letter_fee']:,.2f}"),
             ("Letter date", fd(p["letter_date"]))], "Office of Admissions")
    if "marks" not in drop:
        doc(k.path("marksheet.pdf"), "Westfield College", "Statement of Marks - BSc Statistics",
            [("Student", p["marks_name"] or n), ("Qualification", "BSc Statistics"), ("Overall percentage", f"{p['marks']}%"),
             ("Year of completion", "2026")], "Controller of Examinations")
    if "g_id" not in drop:
        photo_id(k.path("guarantor_id.pdf"), p["g_id_name"] or p["g_name"], p["g_dob"], p["g_expiry"], "NID-2217-6640")
    for m, key in (("2026-07", "jul"), ("2026-08", "aug"), ("2026-09", "sep")):
        if f"gpay_{key}" not in drop:
            who = p["g_pay_name"] if (p["g_pay_name"] and key == "aug") else p["g_name"]
            payslip(k.path(f"guarantor_payslip_{key}.pdf"), "Eastgate Hospital Trust", who, m, p["g_pay"])
    if p["scholarship_letter"]:
        doc(k.path("scholarship_letter.pdf"), p["inst"], "Scholarship Award Letter",
            [("Awarded to", n), ("Scholarship amount", f"{p['scholarship']:,.2f}"), ("Letter date", fd("2026-08-25"))], "Scholarship Committee")
    for fn in extra or []:
        fn(k)
    k.save()


def build_edu() -> None:
    allp = {f"RD-0{i}": P for i in range(1, 8)} | {"RD-08": NR}
    allr = {r: PASS for r in ("EL-01", "EL-02", "EL-03", "EL-04", "EL-05", "EL-06", "VR-01", "VR-02", "VR-03", "VR-04")}
    edu_pack("E1-happy-path", "Complete pack, no scholarship, guarantor earns $4,200, marks 72%.", exp(allp, allr))

    def foreign(k):
        doc(k.path("valuation_report.pdf"), "Stonebridge Valuers", "Residential Property Valuation Report",
            [("Property address", "Plot 14, Orchid Crescent"), ("Market value", "415,000.00"), ("Valuation date", "18 Aug 2026")])
        doc(k.path("gold_appraisal.pdf"), "Sterling Assay House", "Jewellery Appraisal Certificate",
            [("Owner", "Arjun Thakur"), ("Purity", "22 karat"), ("Net weight", "58.0 g")])
    edu_pack("E2-missing-and-foreign-documents", "No marksheet, no guarantor ID, no August guarantor payslip; a property valuation and a gold appraisal are mixed in.",
             exp({"RD-05": M, "RD-06": M, "RD-07": "incomplete"}, {"EL-04": REV, "EL-05": REV, "VR-04": REV}, not_relevant=2),
             drop=("marks", "g_id", "gpay_aug"), extra=[foreign])
    edu_pack("E3-stale-and-expired", "Admission letter dated 30 Jun 2025, guarantor's ID expired 31 Aug 2026, utility bill dated 20 May 2026.",
             exp({"RD-03": OOD, "RD-04": OOD, "RD-06": OOD}, {}), letter_date="2025-06-30", g_expiry="2026-08-31", poa="2026-05-20")
    edu_pack("E4-someone-elses-documents", "The marksheet is another student's and the August payslip belongs to someone who is not the guarantor.",
             exp({"RD-05": M, "RD-07": "incomplete"}, {"EL-04": REV, "EL-05": REV}), marks_name="Divya Pillai", g_pay_name="Anil Rao")
    edu_pack("E5-conflicts-and-threshold-failures", "Fee, institution and guarantor name disagree with documents; marks 54%; guarantor pay $2,400; loan too large; course starts in 2028; scanned ID.",
             exp({}, {"EL-02": FAIL, "EL-03": FAIL, "EL-04": FAIL, "EL-05": FAIL, "EL-06": FAIL, "VR-02": FAIL, "VR-03": FAIL, "VR-04": FAIL}),
             fee=22000, loan=44000, start="2028-02-01", marks=54, g_pay=2400.0, inst="Aldermoor University", letter_inst="Aldermoor Institute of Technology",
             g_id_name="Suresh Nair", scan_id=True)
    edu_pack("E6-scholarship-letter-missing-and-form-gaps", "A $3,000 scholarship is declared but there is no award letter; guarantor name and signature date are blank.",
             exp({"RD-01": "incomplete", "RD-08": M}, {"VR-04": REV}, form_complete=False), scholarship=3000, blank=("Guarantor full name", "Date signed"))
    edu_pack("E7-scholarship-declared-and-provided", "Scholarship declared and award letter supplied: everything passes.",
             exp(allp | {"RD-08": P}, allr), scholarship=3000, scholarship_letter=True)


# ================================================================================================= GOLD / JEWELLERY LOAN
GOLD_POLICY = """
Goldcrest Finance · Gold Jewellery Loan Credit Policy
Version 1.0 · Effective 01 Sep 2026

1. Purpose and scope
This policy sets out the checks completed before a short-term loan secured on gold jewellery goes to credit review. It applies to
individuals pledging jewellery they own. It does not make the credit decision; that is made by an authorised underwriter. No income
documents are collected for this product.

2. Definitions
Submission date: the date in the "Received on" box, under For office use only, on page 2 of the application form. Every date and period in
this policy is measured from it.
Age: completed years on a given date.
Appraised market value: the market value of the pledged jewellery stated on the appraisal certificate.
Matching names: names match if they are the same, ignoring capitalisation and extra spaces.

3. Document types this policy recognises
application_form: the lender's 2-page gold loan application form. Its date is the submission date.
photo_id: a national identity card. Its date is the expiry date.
proof_of_address: a utility bill or bank letter showing name and address. Its date is the bill or letter date.
appraisal_certificate: a certificate from an approved assayer stating the owner, the gross weight in grams, the net weight in grams, the purity
in karat and the market value. Its date is the appraisal date.
ownership_declaration: a declaration signed by the applicant that the pledged jewellery is theirs. Its date is the date signed.
purchase_invoice: a jeweller's invoice for jewellery bought by the applicant, naming the buyer. Its date is the invoice date.

4. Part A - Application form and documents
A1. Application form: required fields. The form is complete only if every field below is filled in.
AF-01 Full name
AF-02 Date of birth
AF-03 Current address
AF-04 Contact phone number
AF-05 Description of jewellery pledged
AF-06 Declared gross weight in grams
AF-07 Source of jewellery (Inherited, Purchased or Gifted)
AF-08 Loan amount requested
AF-09 Loan term in months
AF-10 Applicant signature and date

A2. Required documents
RD-01 Application form. Complete under A1.
RD-02 Photo ID. The applicant's own, and not expired on the submission date.
RD-03 Proof of address. A utility bill or bank letter in the applicant's name, dated no more than 3 months before the submission date.
RD-04 Appraisal certificate. In the applicant's name as owner, dated no more than 1 month before the submission date.
RD-05 Ownership declaration. Signed by the applicant.
RD-06 Purchase invoice. Required only if the source of jewellery on the form is Purchased. It must be in the applicant's name.

5. Part B - Eligibility, credit and verification rules
Eligibility and credit
EL-01 The applicant is at least 18 on the submission date. Evidence: photo ID.
EL-02 The purity on the appraisal certificate is at least 18 karat. Evidence: appraisal certificate.
EL-03 The loan amount is no more than 75% of the appraised market value. Evidence: application form, appraisal certificate.
EL-04 The loan term is no more than 12 months. Evidence: application form.
EL-05 The net weight on the appraisal certificate is at least 10 grams. Evidence: appraisal certificate.
EL-06 The loan amount is at least $500. Evidence: application form.
Verification
VR-01 The full name and date of birth on the form match the photo ID. Evidence: application form, photo ID.
VR-02 The owner named on the appraisal certificate matches the full name on the form. Evidence: application form, appraisal certificate.
VR-03 The declared gross weight on the form is within 5% of the gross weight on the appraisal certificate. Evidence: application form, appraisal certificate.
VR-04 The name on the ownership declaration matches the full name on the form. Evidence: application form, ownership declaration.

6. Referral
If the evidence needed for any item in Part A or Part B is missing, unreadable or contradictory, refer that item for review. Do not
assume or estimate a value. The verification rules (VR-01 to VR-04) exist to compare sources. A mismatch between sources is the
finding: the rule is not satisfied, rather than referred.
"""


def gold_pack(name: str, about: str, expect: dict, *, drop=(), extra=None, **o) -> None:
    p = dict(name="Arjun Thakur", dob="1979-11-02", form_dob=None, gross=62.0, appr_gross=61.5, net=56.2, karat=22, value=3650, loan=2600,
             term=9, source="Inherited", appr_owner=None, appr_date="2026-09-26", decl_name=None, poa="2026-09-11", id_expiry="2030-12-01",
             invoice=False, inv_buyer=None, blank=(), scan_id=False)
    p.update(o)
    k = Pack("gold", name, about, expect)
    n = p["name"]
    if "form" not in drop:
        f = [("Full name", n), ("Date of birth", fd(p["form_dob"] or p["dob"])), ("Current address", "5 Marigold Court, Ravenscar 30118"),
             ("Contact phone number", "072 9904 1157"), ("Description of jewellery pledged", "Gold necklace and two bangles"),
             ("Declared gross weight in grams", f"{p['gross']}"),
             ("Source of jewellery (Inherited, Purchased or Gifted)", p["source"]), ("Loan amount requested", f"{p['loan']:,.2f}"),
             ("Loan term in months", f"{p['term']}"), ("Applicant signature", n), ("Date signed", fd("2026-10-04"))]
        f = [(a, None if a in p["blank"] else b) for a, b in f]
        form(k.path("application_form.pdf"), "Goldcrest Finance", "Gold Loan Application Form (GL-APP-01)", f)
    if "id" not in drop:
        photo_id(k.path("id_card.pdf"), n, p["dob"], p["id_expiry"], "NID-3318-7742")
        if p["scan_id"]:
            scanned(k.path("id_card.pdf"))
    if "poa" not in drop:
        utility_bill(k.path("utility_bill.pdf"), n, "5 Marigold Court, Ravenscar 30118", p["poa"])
    if "appraisal" not in drop:
        doc(k.path("appraisal_certificate.pdf"), "Sterling Assay House", "Jewellery Appraisal Certificate",
            [("Owner", p["appr_owner"] or n), ("Items", "Necklace, 2 bangles"), ("Gross weight", f"{p['appr_gross']} g"), ("Net weight", f"{p['net']} g"),
             ("Purity", f"{p['karat']} karat"), ("Market value", f"{p['value']:,.2f}"), ("Appraisal date", fd(p["appr_date"]))],
            "Sterling Assay House · Approved assayer")
    if "decl" not in drop:
        doc(k.path("ownership_declaration.pdf"), "Goldcrest Finance", "Declaration of Ownership of Pledged Jewellery",
            [("Declarant", p["decl_name"] or n), ("Statement", "I declare that the jewellery pledged is mine and free of any claim."),
             ("Signature", p["decl_name"] or n), ("Date signed", fd("2026-10-03"))])
    if p["invoice"]:
        doc(k.path("purchase_invoice.pdf"), "Lakshmi Jewellers", "Tax Invoice",
            [("Buyer", p["inv_buyer"] or n), ("Items", "Gold necklace 22k, 2 bangles 22k"), ("Invoice date", fd("2024-11-16")), ("Amount", "3,120.00")], "Lakshmi Jewellers")
    for fn in extra or []:
        fn(k)
    k.save()


def build_gold() -> None:
    allp = {f"RD-0{i}": P for i in range(1, 6)} | {"RD-06": NR}
    allr = {r: PASS for r in ("EL-01", "EL-02", "EL-03", "EL-04", "EL-05", "EL-06", "VR-01", "VR-02", "VR-03", "VR-04")}
    gold_pack("G1-happy-path", "Inherited jewellery, 22k, appraised $3,650, loan $2,600 over 9 months; no invoice needed.", exp(allp, allr))

    def foreign(k):
        payslip(k.path("payslip_sep.pdf"), "Ridgeway Logistics Pvt Ltd", "Arjun Thakur", "2026-09", 3100.0)
        doc(k.path("business_registration.pdf"), "Corporate Registry", "Certificate of Registration",
            [("Business name", "Thakur Hardware LLP"), ("Registration number", "BRN-2018-120045"), ("Valid until", "31 Mar 2027")])
    gold_pack("G2-missing-and-foreign-documents", "No appraisal certificate and no ownership declaration; a payslip and a business registration are mixed in.",
              exp({"RD-04": M, "RD-05": M}, {"EL-02": REV, "EL-03": REV, "EL-05": REV, "VR-02": REV, "VR-03": REV, "VR-04": REV}, not_relevant=1),
              drop=("appraisal", "decl"), extra=[foreign])
    gold_pack("G3-stale-and-expired", "Appraisal dated 10 Jul 2026, ID expired 31 Aug 2026, utility bill dated 2 May 2026.",
              exp({"RD-02": OOD, "RD-03": OOD, "RD-04": OOD}, {}), appr_date="2026-07-10", id_expiry="2026-08-31", poa="2026-05-02")
    gold_pack("G4-someone-elses-documents", "The appraisal names another owner and the ownership declaration is signed by someone else.",
              exp({"RD-04": M, "RD-05": M}, {"EL-02": REV, "EL-03": REV, "EL-05": REV, "VR-02": REV, "VR-03": REV, "VR-04": REV}),
              appr_owner="Nikhil Bose", decl_name="Nikhil Bose")
    gold_pack("G5-conflicts-and-threshold-failures", "Scanned ID with a different birth date; weights disagree; 14 karat, net 8.5 g; loan above 75% of value; 18 month term.",
              exp({}, {"EL-02": FAIL, "EL-03": FAIL, "EL-04": FAIL, "EL-05": FAIL, "VR-01": FAIL, "VR-03": FAIL}),
              form_dob="1979-02-11", gross=62.0, appr_gross=52.0, net=8.5, karat=14, value=3650, loan=3500, term=18, scan_id=True)
    gold_pack("G6-invoice-required-but-missing-and-form-gaps", "Source is Purchased so an invoice is required and absent; loan amount and signature date blank.",
              exp({"RD-01": "incomplete", "RD-06": M}, {"EL-03": REV, "EL-06": REV}, form_complete=False), source="Purchased",
              blank=("Loan amount requested", "Date signed"))
    gold_pack("G7-invoice-required-and-provided", "Purchased jewellery with a purchase invoice in the applicant's name: everything passes.",
              exp(allp | {"RD-06": P}, allr), source="Purchased", invoice=True)


# ================================================================================================= BUSINESS LOAN
BIZ_POLICY = """
Ironbridge Commercial Bank · Small Business Loan Credit Policy
Version 1.0 · Effective 01 Sep 2026

1. Purpose and scope
This policy sets out the checks completed before an application for a small business term loan goes to credit review. It applies to
established businesses applying through their owner. It does not make the credit decision; that is made by an authorised underwriter.

2. Definitions
Submission date: the date in the "Received on" box, under For office use only, on page 2 of the application form. Every date and period in
this policy is measured from it.
Required months: the 6 calendar months before the month of the submission date. For a submission in October 2026 these are April, May, June,
July, August and September 2026.
Age: completed years on a given date.
Months in business: completed calendar months from the date the business was established to the submission date.
Average monthly credits: the average of the total credits on the business bank statements for the required months.
Annual turnover: the total turnover for the latest financial year stated on the profit and loss statement.
Matching names: names match if they are the same, ignoring capitalisation and extra spaces. Business names match on the same basis.

3. Document types this policy recognises
application_form: the lender's 2-page business loan application form. Its date is the submission date.
photo_id: the owner's national identity card. Its date is the expiry date.
proof_of_address: a utility bill or bank letter showing the business address. Its date is the bill or letter date.
business_registration: a certificate of registration for the business naming the business, its registration number and the date it is valid until.
Its date is the valid-until date.
business_bank_statement: a monthly statement of the business current account. Its period is the statement month. One is needed per month.
profit_and_loss: a profit and loss statement for the latest financial year, stating turnover and net profit. Its date is the date of the statement.
business_tax_return: the business tax return for the latest financial year, stating gross receipts. Its date is the date of filing.
collateral_valuation: an independent valuation of the asset offered as security, stating the market value. Its date is the valuation date.

4. Part A - Application form and documents
A1. Application form: required fields. The form is complete only if every field below is filled in.
AF-01 Owner full name
AF-02 Owner date of birth
AF-03 Business name
AF-04 Business address
AF-05 Business registration number
AF-06 Date business established
AF-07 Annual turnover declared
AF-08 Loan amount and term in months
AF-09 Loan purpose
AF-10 Applicant signature and date

A2. Required documents
RD-01 Application form. Complete under A1.
RD-02 Owner's photo ID. The owner's own, and not expired on the submission date.
RD-03 Business registration certificate. For the business named on the form, not expired on the submission date.
RD-04 Business bank statements. A statement for each of the required months.
RD-05 Profit and loss statement. Dated no more than 18 months before the submission date.
RD-06 Business tax return. Dated no more than 18 months before the submission date.
RD-07 Proof of business address. A utility bill or bank letter for the business address, dated no more than 3 months before the submission date.
RD-08 Collateral valuation. Required only if the loan amount is more than $100,000. Dated no more than 6 months before the submission date.

5. Part B - Eligibility, credit and verification rules
Eligibility and credit
EL-01 The business has been in business for at least 24 months on the submission date. Evidence: application form.
EL-02 Annual turnover is at least $150,000. Evidence: profit and loss statement.
EL-03 Net profit on the profit and loss statement is greater than zero. Evidence: profit and loss statement.
EL-04 Average monthly credits are at least $12,000. Evidence: business bank statements.
EL-05 No payment on the business bank statements was returned or unpaid. Evidence: business bank statements.
EL-06 The loan amount is no more than 50% of annual turnover. Evidence: application form, profit and loss statement.
EL-07 The owner is at least 21 on the submission date. Evidence: photo ID.
Verification
VR-01 The owner's full name and date of birth on the form match the photo ID. Evidence: application form, photo ID.
VR-02 Annual turnover declared on the form is within 10% of annual turnover on the profit and loss statement. Evidence: application form, profit and loss statement.
VR-03 The registration number on the form equals the registration number on the registration certificate. Evidence: application form, registration certificate.
VR-04 The business name on the form matches the business name on the registration certificate. Evidence: application form, registration certificate.
VR-05 Gross receipts on the tax return are within 5% of annual turnover on the profit and loss statement. Evidence: tax return, profit and loss statement.

6. Referral
If the evidence needed for any item in Part A or Part B is missing, unreadable or contradictory, refer that item for review. Do not
assume or estimate a value. The verification rules (VR-01 to VR-05) exist to compare sources. A mismatch between sources is the
finding: the rule is not satisfied, rather than referred.
"""


def biz_pack(name: str, about: str, expect: dict, *, drop=(), extra=None, **o) -> None:
    p = dict(owner="Meera Kapoor", dob="1984-04-09", form_dob=None, biz="Kapoor Textiles LLP", form_biz=None, reg="BRN-2019-448210", form_reg=None,
             est="2019-03-01", turnover=192000, declared=190000, tax_gross=191000, profit=31500, credits=14500.0, credit_bad=None, loan=80000,
             term=36, reg_valid="2027-03-31", reg_owner=None, pl_date="2026-06-30", tax_date="2026-07-15", poa="2026-09-10",
             id_expiry="2031-02-14", collateral=False, coll_date="2026-08-12", returned=False, blank=(), scan_id=False, stmt_name=None)
    p.update(o)
    k = Pack("business", name, about, expect)
    n, biz = p["owner"], p["biz"]
    addr = "Unit 7, Weavers Row, Harlow Park 40855"
    if "form" not in drop:
        f = [("Owner full name", n), ("Owner date of birth", fd(p["form_dob"] or p["dob"])), ("Business name", p["form_biz"] or biz),
             ("Business address", addr), ("Business registration number", p["form_reg"] or p["reg"]), ("Date business established", fd(p["est"])),
             ("Annual turnover declared", f"{p['declared']:,.2f}"), ("Loan amount and term in months", f"{p['loan']:,.2f} over {p['term']} months"),
             ("Loan purpose", "Purchase of two industrial looms"), ("Applicant signature", n), ("Date signed", fd("2026-10-04"))]
        f = [(a, None if a in p["blank"] else b) for a, b in f]
        form(k.path("application_form.pdf"), "Ironbridge Commercial Bank", "Business Loan Application Form (BL-APP-01)", f)
    if "id" not in drop:
        photo_id(k.path("owner_id.pdf"), n, p["dob"], p["id_expiry"], "NID-5502-3871")
        if p["scan_id"]:
            scanned(k.path("owner_id.pdf"))
    if "reg" not in drop:
        doc(k.path("business_registration.pdf"), "Harlow Park Corporate Registry", "Certificate of Registration",
            [("Business name", biz), ("Registered owner", p["reg_owner"] or n), ("Registration number", p["reg"]), ("Valid until", fd(p["reg_valid"]))],
            "Harlow Park Corporate Registry")
    for m, key in (("2026-04", "apr"), ("2026-05", "may"), ("2026-06", "jun"), ("2026-07", "jul"), ("2026-08", "aug"), ("2026-09", "sep")):
        if f"st_{key}" not in drop:
            who = p["stmt_name"] if (p["stmt_name"] and key == "aug") else biz
            statement(k.path(f"business_statement_{key}.pdf"), "Larkfield Bank", who, m, p["credits"], "Customer receipts",
                      returned=p["returned"] and key == "jun", acct_type="Business current account statement")
    if "pl" not in drop:
        doc(k.path("profit_and_loss.pdf"), biz, "Profit and Loss Statement - Financial year 2025-26",
            [("Business", biz), ("Financial year", "2025-26"), ("Turnover", f"{p['turnover']:,.2f}"), ("Net profit", f"{p['profit']:,.2f}"),
             ("Statement date", fd(p["pl_date"]))], "Prepared by Dunmore & Associates, Chartered Accountants")
    if "tax" not in drop:
        doc(k.path("business_tax_return.pdf"), "Glenhallow Revenue Office", "Business Tax Return 2025-26",
            [("Business", biz), ("Tax year", "2025-26"), ("Gross receipts", f"{p['tax_gross']:,.2f}"), ("Date of filing", fd(p["tax_date"]))],
            "Glenhallow Revenue Office · Acknowledgement of filing")
    if "poa" not in drop:
        utility_bill(k.path("business_utility_bill.pdf"), biz, addr, p["poa"])
    if p["collateral"]:
        doc(k.path("collateral_valuation.pdf"), "Stonebridge Valuers", "Valuation of Plant and Machinery",
            [("Asset", "Two industrial looms"), ("Owner", biz), ("Market value", "142,000.00"), ("Valuation date", fd(p["coll_date"]))], "Stonebridge Valuers")
    for fn in extra or []:
        fn(k)
    k.save()


def build_biz() -> None:
    allp = {f"RD-0{i}": P for i in range(1, 8)} | {"RD-08": NR}
    allr = {r: PASS for r in ("EL-01", "EL-02", "EL-03", "EL-04", "EL-05", "EL-06", "EL-07", "VR-01", "VR-02", "VR-03", "VR-04", "VR-05")}
    biz_pack("B1-happy-path", "Six months of statements, turnover $192k, loan $80k: nothing needs collateral.", exp(allp, allr))

    def foreign(k):
        doc(k.path("marksheet.pdf"), "Westfield College", "Statement of Marks", [("Student", "Kavya Menon"), ("Overall percentage", "72%")])
        doc(k.path("sale_agreement.pdf"), "Millbrook Conveyancing Partners", "Agreement for Sale of Residential Property",
            [("Buyer", "Priya Nambiar"), ("Purchase price", "420,000.00")])
    biz_pack("B2-missing-and-foreign-documents", "No April statement, no profit and loss, no tax return; a marksheet and a house sale agreement are mixed in.",
             exp({"RD-04": "incomplete", "RD-05": M, "RD-06": M}, {"EL-02": REV, "EL-03": REV, "EL-04": REV, "EL-06": REV, "VR-02": REV, "VR-05": REV}, not_relevant=2),
             drop=("st_apr", "pl", "tax"), extra=[foreign])
    biz_pack("B3-stale-and-expired", "Registration expired 30 Jun 2026, profit and loss dated 31 Mar 2024, utility bill dated 14 May 2026, ID expired.",
             exp({"RD-02": OOD, "RD-03": OOD, "RD-05": OOD, "RD-07": OOD}, {}), reg_valid="2026-06-30", pl_date="2024-03-31", poa="2026-05-14", id_expiry="2026-09-30")
    biz_pack("B4-someone-elses-documents", "The registration certificate is for a business owned by someone else and the August statement is another company's.",
             exp({"RD-03": M, "RD-04": "incomplete"}, {"EL-04": REV, "VR-03": REV, "VR-04": REV}), reg_owner="Ravi Sundar", biz="Kapoor Textiles LLP",
             stmt_name="Sundar Traders Pvt Ltd")
    biz_pack("B5-conflicts-and-threshold-failures", "Declared turnover, registration number, business name and tax gross receipts disagree; net loss; credits $9k; returned payment; loan too large; business only 16 months old.",
             exp({"RD-08": P}, {"EL-01": FAIL, "EL-03": FAIL, "EL-04": FAIL, "EL-05": FAIL, "EL-06": FAIL, "VR-02": FAIL, "VR-03": FAIL, "VR-04": FAIL, "VR-05": FAIL}),
             est="2025-06-01", declared=250000, tax_gross=150000, profit=-4200, credits=9000.0, returned=True, loan=120000, form_reg="BRN-2019-448999",
             form_biz="Kapoor Textile Mills LLP", collateral=True, scan_id=True)
    biz_pack("B6-collateral-required-but-missing-and-form-gaps", "Loan $110k needs a collateral valuation and none is supplied; business address and signature date blank.",
             exp({"RD-01": "incomplete", "RD-08": M}, {}, form_complete=False), turnover=260000, declared=255000, tax_gross=258000, credits=21000.0, loan=110000,
             blank=("Business address", "Date signed"))
    biz_pack("B7-collateral-required-and-provided", "Loan $110k with a collateral valuation: everything passes.",
             exp(allp | {"RD-08": P}, allr), turnover=260000, declared=255000, tax_gross=258000, credits=21000.0, loan=110000, collateral=True)


# ================================================================================================= main
def main() -> int:
    for sub in ("packs", "expected"):
        for loan in ("home", "education", "gold", "business"):   # leave other loans (e.g. family) alone
            shutil.rmtree(OUT / sub / loan, ignore_errors=True)
    (OUT / "policies").mkdir(parents=True, exist_ok=True)
    for fname, text in (("home_loan_policy_v1.pdf", HOME_POLICY), ("education_loan_policy_v2.pdf", EDU_POLICY),
                        ("gold_loan_policy_v1.pdf", GOLD_POLICY), ("business_loan_policy_v1.pdf", BIZ_POLICY)):
        policy_pdf(OUT / "policies" / fname, text)
    build_home(); build_edu(); build_gold(); build_biz()
    n = sum(1 for _ in (OUT / "expected").glob("*/*.json"))
    print(f"wrote 4 policies and {n} packs to {OUT}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
