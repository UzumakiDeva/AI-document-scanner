"""Build the manual test packs for the 'additional fields' and 'additional documents' features.

Every pack starts from the practice pack PK-03 (same applicant, Owen Hartley; submission date 2026-10-05), so the
standard results stay the same and only the new feature changes. The standard PDFs are patched in place (extra labelled
lines low on the page), which keeps their templates readable. New document kinds are generated from scratch.

    .venv/bin/python evals/make_new_feature_packs.py        # writes test_packs/
Expected behaviour of each pack is in test_packs/README.md. Synthetic data only.
"""
import shutil
import sys
from pathlib import Path

import pymupdf

BASE = Path("starter_kit/practice_packs/PK-03")
OUT = Path("test_packs")
FONT = "helv"


def patch(src: Path, dst: Path, lines: dict[int, list[str]], y0: float = 540) -> None:
    """Copy a PDF and add plain 'Label: value' lines on the given pages (0-based), low on the page."""
    doc = pymupdf.open(src)
    for page_no, rows in lines.items():
        page = doc[page_no]
        y = y0
        for row in rows:
            page.insert_text((57, y), row, fontsize=10.5, fontname=FONT)
            y += 18
    doc.save(dst)


def patch_payslip_jul(d: Path, rows: list[str]) -> None:
    """PK-03 holds a deliberate duplicate of the July payslip (upload_0417.pdf). Patch both, or it stops being one."""
    patch(BASE / "payslip_jul.pdf", d / "payslip_jul.pdf", {0: rows})
    shutil.copy(d / "payslip_jul.pdf", d / "upload_0417.pdf")


def make_doc(dst: Path, title: str, issuer: str, rows: list[tuple[str, str]], footer: str) -> None:
    """A simple one-page document of a kind the standard types do not know."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((57, 70), issuer, fontsize=16, fontname="hebo")
    page.insert_text((57, 100), title, fontsize=13, fontname="hebo")
    y = 140
    for label, value in rows:
        page.insert_text((57, y), label, fontsize=10, fontname=FONT, color=(0.35, 0.35, 0.35))
        page.insert_text((57, y + 14), value, fontsize=11.5, fontname=FONT)
        y += 40
    page.insert_text((57, 808), footer, fontsize=8, fontname=FONT)
    doc.save(dst)


def tax_return(dst: Path, person: str, year: str, dated: str, income: str) -> None:
    make_doc(dst, f"Annual Tax Return {year}", "Glenhallow Revenue Office",
             [("Taxpayer name", person), ("Tax year", year), ("Date of assessment", dated),
              ("Total income declared", income), ("Tax payable", "$4,310.00"), ("Taxpayer reference", "GRO-55-20931")],
             "Glenhallow Revenue Office  ·  Notice of assessment  ·  Confidential")


def insurance(dst: Path, person: str, expires: str) -> None:
    make_doc(dst, "Home Contents Insurance Certificate", "Brightshield Insurance plc",
             [("Policyholder", person), ("Policy number", "BS-HC-774120"), ("Cover starts", "01 Jan 2026"),
              ("Cover expires", expires), ("Sum insured", "$30,000.00")],
             "Brightshield Insurance plc  ·  Certificate of insurance")


def vehicle(dst: Path, person: str, expires: str) -> None:
    make_doc(dst, "Vehicle Registration Certificate", "Glenhallow Transport Authority",
             [("Registered keeper", person), ("Registration number", "GH 26 KTR"), ("Registered on", "14 Mar 2024"),
              ("Registration expires", expires)],
             "Glenhallow Transport Authority  ·  Registration certificate")


def pack(name: str) -> Path:
    d = OUT / name
    d.mkdir(parents=True, exist_ok=True)
    for f in BASE.glob("*.pdf"):
        shutil.copy(f, d / f.name)
    return d


def main() -> None:
    for old in OUT.glob("*/") if OUT.exists() else []:  # rebuild the packs only; README.md in the folder is kept
        if old.is_dir():
            shutil.rmtree(old)
    OUT.mkdir(exist_ok=True)
    # ---------------------------------------------------------------- additional FIELDS
    d = pack("A1-payslip-new-fields")
    patch_payslip_jul(d, ["Overtime pay: $400.00", "Tax code: 1257L", "Cost centre: CR-STORES-04"])
    patch(BASE / "payslip_sep.pdf", d / "payslip_sep.pdf", {0: ["Overtime pay: $250.00", "Tax code: 1257L", "Cost centre: CR-STORES-04"]})

    d = pack("A2-application-form-new-fields")
    patch(BASE / "application_form.pdf", d / "application_form.pdf",
          {0: ["Number of dependants: 2", "Preferred contact time: Evenings"], 1: ["Existing customer: No", "Referral code: HLF-REF-0098"]})

    d = pack("A3-bank-statement-new-fields")
    for m in ("jul", "aug", "sep"):
        patch(BASE / f"statement_{m}.pdf", d / f"statement_{m}.pdf",
              {0: ["Overdraft limit: $500.00", "Average daily balance: $1,420.55"]}, y0=560)

    d = pack("A4-protected-labels-never-offered")
    patch_payslip_jul(d, ["Gender: Female", "Nationality: Glenhallow", "Religion: None stated", "Marital status: Single", "Cost centre: CR-STORES-04"])

    d = pack("A5-all-documents-new-fields")
    patch(BASE / "application_form.pdf", d / "application_form.pdf",
          {0: ["Number of dependants: 2"], 1: ["Referral code: HLF-REF-0098"]})
    patch_payslip_jul(d, ["Overtime pay: $400.00", "Tax code: 1257L"])
    patch(BASE / "payslip_sep.pdf", d / "payslip_sep.pdf", {0: ["Overtime pay: $250.00", "Tax code: 1257L"]})
    for m in ("jul", "aug", "sep"):
        patch(BASE / f"statement_{m}.pdf", d / f"statement_{m}.pdf", {0: ["Overdraft limit: $500.00"]}, y0=560)

    # ---------------------------------------------------------------- values that answer a RULE FACT (A6-A8)
    d = pack("A6-payslip-start-date-agrees")
    patch_payslip_jul(d, ["Date joined: 12 Apr 2021"])
    patch(BASE / "payslip_sep.pdf", d / "payslip_sep.pdf", {0: ["Date joined: 12 Apr 2021"]})

    d = pack("A7-payslip-start-date-conflicts")
    patch_payslip_jul(d, ["Date joined: 03 Feb 2025"])
    patch(BASE / "payslip_sep.pdf", d / "payslip_sep.pdf", {0: ["Date joined: 03 Feb 2025"]})

    d = pack("A8-payslip-employment-type")
    patch_payslip_jul(d, ["Employment type: Permanent"])
    patch(BASE / "payslip_sep.pdf", d / "payslip_sep.pdf", {0: ["Employment type: Permanent"]})

    d = pack("A9-payslip-date-of-birth-model-may-decline")
    patch_payslip_jul(d, ["Date of birth: 05 Nov 1992"])
    patch(BASE / "payslip_sep.pdf", d / "payslip_sep.pdf", {0: ["Date of birth: 05 Nov 1992"]})

    # ---------------------------------------------------------------- additional DOCUMENTS
    d = pack("B1-tax-return-present")
    tax_return(d / "tax_return_owen_2025.pdf", "Owen Hartley", "2025-26", "30 Jun 2026", "$36,480.00")

    d = pack("B2-tax-return-missing-insurance-offered")
    insurance(d / "insurance_certificate.pdf", "Owen Hartley", "31 Dec 2026")

    d = pack("B3-tax-return-someone-else")
    tax_return(d / "tax_return_mira.pdf", "Mira Castellan", "2025-26", "30 Jun 2026", "$41,200.00")

    d = pack("B4-old-and-expired")
    tax_return(d / "tax_return_owen_2022.pdf", "Owen Hartley", "2022-23", "31 May 2023", "$33,900.00")
    vehicle(d / "vehicle_registration.pdf", "Owen Hartley", "31 Dec 2025")

    d = pack("B5-three-new-kinds-all-valid")
    tax_return(d / "tax_return_owen_2025.pdf", "Owen Hartley", "2025-26", "30 Jun 2026", "$36,480.00")
    insurance(d / "insurance_certificate.pdf", "Owen Hartley", "31 Dec 2026")
    vehicle(d / "vehicle_registration.pdf", "Owen Hartley", "31 Mar 2027")

    d = pack("C1-fields-and-documents-together")
    patch_payslip_jul(d, ["Overtime pay: $400.00", "Tax code: 1257L"])
    patch(BASE / "payslip_sep.pdf", d / "payslip_sep.pdf", {0: ["Overtime pay: $250.00", "Tax code: 1257L"]})
    tax_return(d / "tax_return_owen_2025.pdf", "Owen Hartley", "2025-26", "30 Jun 2026", "$36,480.00")
    insurance(d / "insurance_certificate.pdf", "Owen Hartley", "31 Dec 2026")

    # PK-03 baseline for comparison: unchanged copy
    pack("Z0-baseline-unchanged-PK-03")
    print(f"wrote {sum(1 for x in OUT.iterdir() if x.is_dir())} packs to {OUT}/")


if __name__ == "__main__":
    sys.exit(main())
