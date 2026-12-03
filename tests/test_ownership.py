"""Whose a document is: people, businesses and properties, and a guarantor's copy of a standard kind."""
from pathlib import Path

import pytest

from precheck.agents import doc_review as D
from precheck.agents.ingest import IngestedDoc, IngestedPage
from precheck.core.llm import Ledger
from precheck.core.policy_spec import DocTypeDecl, PolicySpec

FORM = "Business Loan Application Form\nOwner: Meera Kapoor\nBusiness: Kapoor Textiles LLP\nAddress: Unit 7, Weavers Row, Harlow Park 40855"


def doc(name, text):
    return IngestedDoc(file=name, sha256=name * 8, pages=[IngestedPage(number=1, text=text + " padding words here for the length check " + name, is_scan=False)])


def types():
    mk = lambda i, **k: DocTypeDecl(id=i, name=i, description=i, **k)
    return [mk("application_form", is_form=True), mk("photo_id"), mk("guarantor_photo_id", owner="any", subject="guarantor", same_kind_as="photo_id"),
            mk("business_bank_statement", owner="any"), mk("valuation_report", owner="any")]


def run(readings):
    docs = [doc(f, f"{f} text") for f in readings]
    docs[0].pages[0].text = FORM + " padding words here for the length check form.pdf"

    def llm(**kw):
        f = next(d.file for d in docs if d.text in kw["user"])
        return readings[f]
    return {r.result.file: r.result for r in D.review_pack(docs, Path("."), Ledger(), types=types(), llm=llm)}


@pytest.fixture(autouse=True)
def no_cache(monkeypatch):
    monkeypatch.setattr(D, "_cache_get", lambda k: None)
    monkeypatch.setattr(D, "_cache_put", lambda k, d: None)


def reading(type_, person=None, subjects=(), refs=()):
    return {"type": type_, "person_name": person, "subjects": list(subjects), "references": list(refs), "date_or_period": None,
            "issuer": "x", "legible": "yes"}


def test_name_order_does_not_matter():
    r = run({"form.pdf": reading("application_form", "Kapoor Meera"), "id.pdf": reading("photo_id", "Meera Kapoor")})
    assert r["id.pdf"].belongs_to == "applicant"


def test_documents_about_the_applicants_business_or_property_are_tied_to_the_applicant():
    r = run({"form.pdf": reading("application_form", "Meera Kapoor"),
             "st.pdf": reading("business_bank_statement", None, [{"name": "Kapoor Textiles LLP", "kind": "organisation"}]),
             "val.pdf": reading("valuation_report", None, [], ["Unit 7, Weavers Row, Harlow Park 40855"]),
             "other.pdf": reading("business_bank_statement", None, [{"name": "Sundar Traders Pvt Ltd", "kind": "organisation"}])})
    assert (r["st.pdf"].belongs_to, r["st.pdf"].relevant) == ("applicant", "yes")
    assert r["val.pdf"].belongs_to == "applicant"
    assert r["other.pdf"].belongs_to == "someone_else"


def test_the_same_kind_of_document_for_another_person_is_that_persons_type():
    r = run({"form.pdf": reading("application_form", "Meera Kapoor"), "id.pdf": reading("photo_id", "Meera Kapoor"),
             "gid.pdf": reading("photo_id", "Ravi Kapoor")})
    assert r["id.pdf"].type == "photo_id" and r["gid.pdf"].type == "guarantor_photo_id" and r["gid.pdf"].relevant == "yes"


def test_one_requirement_cannot_serve_two_owners():
    spec = {"policy_version": "1", "definitions": {}, "facts": [], "form_fields": [], "rules": [],
            "doc_types": [{"id": "photo_id", "name": "ID", "description": "ID"}],
            "required_documents": [{"id": "RD-02", "name": "ID", "doc_type": "photo_id", "requirement": "r", "owner": "applicant"},
                                   {"id": "RD-06", "name": "Guarantor ID", "doc_type": "photo_id", "requirement": "r", "owner": "any"}]}
    with pytest.raises(ValueError, match="separate"):
        PolicySpec.model_validate(spec)


def test_role_type_is_tied_to_the_kind_it_copies():
    spec = {"policy_version": "1", "definitions": {}, "facts": [], "form_fields": [], "rules": [], "required_documents": [],
            "doc_types": [{"id": "guarantor_payslip", "name": "P", "description": "P", "subject": "guarantor"}]}
    assert next(t for t in PolicySpec.model_validate(spec).doc_types if t.id == "guarantor_payslip").same_kind_as == "payslip"


def test_two_roles_of_one_kind_are_told_apart_by_the_form():
    """Father's and mother's cards are both photo IDs; the label before the name on the form says which is which,
    whatever order the card prints the name in."""
    from precheck.agents.doc_review import _role_on_form
    from precheck.core.policy_spec import DocTypeDecl
    roles = [DocTypeDecl(id="father_photo_id", name="f", description="f", subject="father", same_kind_as="photo_id"),
             DocTypeDecl(id="mother_photo_id", name="m", description="m", subject="mother", same_kind_as="photo_id")]
    form = "father's full name rajan iyer father's date of birth 14 apr 1968 mother's full name lakshmi iyer mother's date of birth 2 aug 1971"
    assert _role_on_form("Rajan Iyer", roles, form) == "father_photo_id"
    assert _role_on_form("Iyer Rajan", roles, form) == "father_photo_id"
    assert _role_on_form("LAKSHMI IYER", roles, form) == "mother_photo_id"
    assert _role_on_form("Geeta Bhandari", roles, form) is None
