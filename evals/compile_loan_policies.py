"""Compile the four loan policies (same call the app's policy upload makes) and print what each was read as."""
import json, sys
from pathlib import Path
from precheck.agents import policy as pa
from precheck.core import expr as X
from precheck.core.llm import Ledger

for pdf in sorted(Path("loan_tests/policies").glob("*.pdf")):
    led = Ledger()
    spec = pa.compile_policy(pa.policy_text(pdf), ledger=led, verify=True)
    Path("loan_tests/out").mkdir(exist_ok=True)
    Path(f"loan_tests/out/{pdf.stem}.spec.json").write_text(spec.model_dump_json(indent=1))
    print("=====", pdf.name, "v", spec.policy_version, "| doc types:", [t.id for t in spec.doc_types if t.id not in ("application_form","photo_id","proof_of_address","payslip","bank_statement","employment_letter","other")])
    print(" required_months", spec.definitions.required_months, "| facts", len(spec.facts), "| form fields", len(spec.form_fields))
    for rd in spec.required_documents:
        print(f"  {rd.id} {rd.doc_type} owner={rd.owner} exp={rd.not_expired} age={rd.max_age_months} per_month={rd.per_required_month} only_if={'yes' if rd.only_if else '-'}")
    for r in spec.rules:
        print(f"  {r.id} {'FLAG:'+r.review_note if r.review_note else ''}{' SENSITIVE' if r.sensitive else ''} :: {X.render(r.expr) if r.expr else 'NOT COMPILED: '+str(r.note)}")
