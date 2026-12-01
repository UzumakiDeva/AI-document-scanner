"""Build a revised policy PDF (v2) from policy_v1 text for the robustness dry run.

Changes (all stated in the policy text, nothing else differs):
  EL-01 min age 21 -> 25 | EL-05 min average pay 2,000 -> 2,500 | EL-06 multiple 8 -> 6
  VR-02 tolerance 10% -> 5% | RD-06 threshold 24 -> 36 months of employment
  NEW EL-08 (a rule shape the engine does not know): "No existing loan is in arrears." -> must be needs_review
"""
import sys
from pathlib import Path

import pymupdf

REPL = [("at least 21 on", "at least 25 on"), ("at least $2,000", "at least $2,500"), ("no more than 8 times", "no more than 6 times"),
        ("within 10% of", "within 5% of"), ("fewer than 24 months", "fewer than 36 months"),
        ("Version 1.0", "Version 2.0"), ("Effective 01 Sep 2026", "Effective 01 Jan 2027")]
NEW_RULE = "EL-08  No existing loan of the applicant is in arrears.   Credit bureau report"


def build(src="starter_kit/policy_v1.pdf", out="out/policy_v2.pdf") -> Path:
    flat = " ".join(" ".join(p.get_text("text") for p in pymupdf.open(src)).split())
    for a, b in REPL:
        assert a in flat, f"expected phrase not found: {a}"
        flat = flat.replace(a, b)
    flat = flat.replace(" VR-01 ", f" {NEW_RULE} VR-01 ", 1)
    import re
    text = re.sub(r"\s((?:AF|RD|EL|VR)-\d{2}\s)", r"\n\1", flat)  # one item per line, easier to read
    doc = pymupdf.open()
    for chunk in [text[i:i + 2600] for i in range(0, len(text), 2600)]:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(40, 40, 555, 800), chunk, fontsize=9)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    doc.save(out)
    return Path(out)


if __name__ == "__main__":
    print(build(*sys.argv[1:]))
