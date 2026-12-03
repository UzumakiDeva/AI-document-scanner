"""Build policy v3 from policy_v1 text for the "no code change" dry run. It adds, all stated in the policy text:
  AF-11  Mother's date of birth (a new form field)          RD-07  Tax return (a kind of document no code knows)
  EL-08  The applicant's mother is at least 50 on the submission date (a rule about another person)
  EL-09  Total income on the tax return is at least 12 times declared net monthly income (a new document, a calculation)
  EL-10  No existing loan of the applicant is in arrears (needs a credit bureau: cannot be read -> needs_review)
  Definition: "Look-back period" is 6 months (used by EL-11); EL-11 Average net pay over the look-back is at least $1,500.
"""
import re
import sys
from pathlib import Path

import pymupdf

REPL = [("Version 1.0", "Version 3.0"), ("Effective 01 Sep 2026", "Effective 01 Jan 2027")]


def build(src="starter_kit/policy_v1.pdf", out="out/policy_v3.pdf") -> Path:
    flat = " ".join(" ".join(p.get_text("text") for p in pymupdf.open(src)).split())
    for a, b in REPL:
        assert a in flat, a
        flat = flat.replace(a, b)
    flat = flat.replace(" AF-10 Applicant signature and date ", " AF-10 Applicant signature and date AF-11 Mother's date of birth ", 1)
    flat = flat.replace(" 4. Part B", " RD-07 Tax return The applicant's most recent annual tax return, dated within the last 24 months before the submission date. 4. Part B", 1)
    flat = flat.replace(" Verification VR-01", " EL-08 The applicant's mother is at least 50 on the submission date. Application form"
                        " EL-09 Total income on the tax return is at least 12 times the declared net monthly income. Tax return, application form"
                        " EL-10 No existing loan of the applicant is in arrears. Credit bureau report"
                        " Verification VR-01", 1)
    flat = flat.replace(" 3. Part A", " Look-back period The 6 calendar months before the month of the submission date. EL-11 is measured over it. 3. Part A", 1)
    flat = flat.replace(" Verification VR-01", " EL-11 Average net monthly pay over the look-back period is at least $1,500. Payslips Verification VR-01", 1)
    text = re.sub(r"\s((?:AF|RD|EL|VR)-\d{2}\s)", r"\n\1", flat)
    doc = pymupdf.open()
    for chunk in [text[i:i + 2600] for i in range(0, len(text), 2600)]:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(40, 40, 555, 800), chunk, fontsize=9)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return Path(out)


if __name__ == "__main__":
    print(build(*sys.argv[1:]))
