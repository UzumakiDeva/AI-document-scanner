"""A policy whose rules depend on the AGE OF THE APPLICANT'S FATHER AND MOTHER, and ten packs for it.

    .venv/bin/python evals/make_parent_age_packs.py     # writes loan_tests/{policies,packs,expected}/ for loan "family"

Father and mother each supply a national ID (the same kind of document as the student's). The age limits differ
(father 65, mother 62) and are measured at maturity (submission date + loan term), so a mix-up of the two parents,
or of a parent with the student, gives a wrong answer. All people are invented. Submission date 2026-10-05.
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from make_loan_policy_packs import (OUT, Pack, PASS, FAIL, REV, P, M, OOD, doc, exp, fd, form, photo_id, policy_pdf, utility_bill)

FAMILY_POLICY = """
Harbourlight Finance · Family-Sponsored Education Loan Policy
Version 1.0 · Effective 01 Sep 2026

1. Purpose and scope
This policy sets out the checks completed before a student's loan that is sponsored by both parents goes to credit review. The
student's father and mother are sponsors; their ages at the end of the loan decide whether they can sponsor. It does not make
the credit decision; that is made by an authorised underwriter.

2. Definitions
Submission date: the date in the "Received on" box, under For office use only, on page 2 of the application form.
Maturity date: the submission date plus the loan term in months stated on the application form.
Age: completed years on a given date.
Matching names: names match if they are the same, ignoring capitalisation and extra spaces.

3. Document types this policy recognises
application_form: the lender's 2-page family-sponsored education loan application form. Its date is the submission date.
photo_id: a national identity card. Its date is the expiry date. The student's, the father's and the mother's cards are all photo IDs;
the card names whose it is.
proof_of_address: a utility bill or bank letter showing name and address. Its date is the bill or letter date.
admission_letter: an offer of admission from the institution stating the student and the course. Its date is the letter date.

4. Part A - Application form and documents
A1. Application form: required fields. The form is complete only if every field below is filled in.
AF-01 Full name of student
AF-02 Date of birth of student
AF-03 Current address
AF-04 Institution name
AF-05 Loan amount requested
AF-06 Loan term in months
AF-07 Father's full name
AF-08 Father's date of birth
AF-09 Mother's full name
AF-10 Mother's date of birth
AF-11 Applicant signature and date

A2. Required documents
RD-01 Application form. Complete under A1.
RD-02 Student's photo ID. The student's own, and not expired on the submission date.
RD-03 Proof of address. A utility bill or bank letter in the student's name, dated no more than 3 months before the submission date.
RD-04 Admission letter. The student's own, dated no more than 12 months before the submission date.
RD-05 Father's photo ID. The father's own card, not expired on the submission date. It need not be in the student's name.
RD-06 Mother's photo ID. The mother's own card, not expired on the submission date. It need not be in the student's name.

5. Part B - Eligibility, credit and verification rules
Eligibility and credit
EL-01 The student is at least 18 on the submission date. Evidence: student's photo ID.
EL-02 The father is no more than 65 on the maturity date. Evidence: father's photo ID, application form.
EL-03 The mother is no more than 62 on the maturity date. Evidence: mother's photo ID, application form.
EL-04 The loan amount is no more than $30,000. Evidence: application form.
Verification
VR-01 The full name and date of birth of the student on the form match the student's photo ID. Evidence: application form, student's photo ID.
VR-02 The father's full name and date of birth on the form match the father's photo ID. Evidence: application form, father's photo ID.
VR-03 The mother's full name and date of birth on the form match the mother's photo ID. Evidence: application form, mother's photo ID.

6. Referral
If the evidence needed for any item in Part A or Part B is missing, unreadable or contradictory, refer that item for review. Do not
assume or estimate a value. The verification rules (VR-01 to VR-03) exist to compare sources. A mismatch between sources is the
finding: the rule is not satisfied, rather than referred.
"""


def fam_pack(name, about, expect, *, drop=(), extra=None, **o):
    p = dict(name="Meera Iyer", dob="2006-02-17", f_name="Rajan Iyer", f_dob="1968-04-14", m_name="Lakshmi Iyer", m_dob="1971-08-02",
             f_id_name=None, m_id_name=None, f_expiry="2031-05-30", m_expiry="2030-11-12", f_form_dob=None, m_form_dob=None,
             loan=24000, term=60, blank=(), swap_files=False)
    p.update(o)
    k = Pack("family", name, about, expect)
    n = p["name"]
    if "form" not in drop:
        f = [("Full name of student", n), ("Date of birth of student", fd(p["dob"])), ("Current address", "27 Marigold Lane, Harbourlight 40117"),
             ("Institution name", "Eastvale University"), ("Loan amount requested", f"{p['loan']:,.2f}"), ("Loan term in months", str(p["term"])),
             ("Father's full name", p["f_name"]), ("Father's date of birth", fd(p["f_form_dob"] or p["f_dob"])),
             ("Mother's full name", p["m_name"]), ("Mother's date of birth", fd(p["m_form_dob"] or p["m_dob"])),
             ("Applicant signature", n), ("Date signed", fd("2026-10-04"))]
        f = [(a, None if a in p["blank"] else b) for a, b in f]
        form(k.path("application_form.pdf"), "Harbourlight Finance", "Family-Sponsored Education Loan Application (FS-APP-01)", f)
    if "id" not in drop:
        photo_id(k.path("student_id.pdf"), n, p["dob"], "2031-02-16", "NID-5521-0093")
    if "poa" not in drop:
        utility_bill(k.path("utility_bill.pdf"), n, "27 Marigold Lane, Harbourlight 40117", "2026-09-12")
    if "letter" not in drop:
        doc(k.path("admission_letter.pdf"), "Eastvale University", "Offer of Admission",
            [("Student", n), ("Course", "BEng Civil Engineering"), ("Letter date", fd("2026-08-14"))], "Office of Admissions")
    father = ("father_id.pdf", p["f_id_name"] or p["f_name"], p["f_dob"], p["f_expiry"], "NID-3318-7724")
    mother = ("mother_id.pdf", p["m_id_name"] or p["m_name"], p["m_dob"], p["m_expiry"], "NID-6402-1185")
    if p["swap_files"]:   # the file called father_id holds the mother's card, and the other way round
        father, mother = (father[0],) + mother[1:], (mother[0],) + father[1:]
    if "f_id" not in drop:
        photo_id(k.path(father[0]), *father[1:])
    if "m_id" not in drop:
        photo_id(k.path(mother[0]), *mother[1:])
    for fn in extra or []:
        fn(k)
    k.save()


def build() -> None:
    for sub in ("packs", "expected"):
        shutil.rmtree(OUT / sub / "family", ignore_errors=True)
    (OUT / "policies").mkdir(parents=True, exist_ok=True)
    policy_pdf(OUT / "policies" / "family_loan_policy_v1.pdf", FAMILY_POLICY)
    allp = {f"RD-0{i}": P for i in range(1, 7)}
    allr = {r: PASS for r in ("EL-01", "EL-02", "EL-03", "EL-04", "VR-01", "VR-02", "VR-03")}
    # maturity 2031-10-05: father (1968-04-14) is 63, mother (1971-08-02) is 60
    fam_pack("F1-happy-path", "Father 63 and mother 60 at maturity: both within their limits (65 and 62).", exp(allp, allr))
    fam_pack("F2-father-too-old", "Father born 1960 is 71 at maturity (limit 65); mother is fine.",
             exp(allp, allr | {"EL-02": FAIL}), f_dob="1960-01-20")
    fam_pack("F3-both-parents-too-old", "Father born 1958 (73) and mother born 1962 (69) at maturity.",
             exp(allp, allr | {"EL-02": FAIL, "EL-03": FAIL}), f_dob="1958-06-03", m_dob="1962-03-09")
    fam_pack("F4-mother-id-missing", "No mother's ID: her age cannot be shown from a document.",
             exp(allp | {"RD-06": M}, allr | {"EL-03": REV, "VR-03": REV}), drop=("m_id",))
    fam_pack("F5-father-id-expired", "Father's card expired on 31 Aug 2026; mother's is valid.",
             exp(allp | {"RD-05": OOD}, {}), f_expiry="2026-08-31")
    fam_pack("F6-form-disagrees-with-ids", "The form gives father's DOB as 1975 (ID says 1968); the mother's card carries a different surname than the form (maiden name?).",
             exp(allp | {"RD-06": M}, allr | {"VR-02": FAIL, "EL-03": REV, "VR-03": REV}), f_form_dob="1975-04-14", m_id_name="Lakshmi Krishnan")
    fam_pack("F7-form-gaps", "Father's name and mother's date of birth are blank on the form (so the father's card cannot be tied to him).",
             exp(allp | {"RD-01": "incomplete", "RD-05": M}, {"EL-02": REV, "VR-02": REV, "VR-03": REV}, form_complete=False), blank=("Father's full name", "Mother's date of birth"))
    fam_pack("F8-ids-in-swapped-files", "The file named father_id holds the mother's card and the other way round: the name on the card decides.",
             exp(allp, allr), swap_files=True)
    # maturity 2031-10-05: father born 1966-10-05 is exactly 65 (passes); mother born 1968-10-05 is exactly 63 (limit 62: fails)
    fam_pack("F9-age-limit-boundaries", "Father is exactly 65 at maturity (passes), mother exactly 63 (limit 62: fails).",
             exp(allp, allr | {"EL-03": FAIL}), f_dob="1966-10-05", m_dob="1968-10-05")
    fam_pack("F10-stranger-id-for-mother", "The card supplied as the mother's is a different woman's and is not named on the form.",
             exp(allp | {"RD-06": M}, allr | {"EL-03": REV, "VR-03": REV}), m_id_name="Geeta Bhandari")
    print(f"wrote family policy and {len(list((OUT / 'expected' / 'family').glob('*.json')))} packs")


if __name__ == "__main__":
    build()
