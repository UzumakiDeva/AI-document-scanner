"""PolicyInput: a policy written in the app as plain text items, instead of uploaded as a PDF.

No rule types, no templates, no preset fields: every form field, document and rule is the user's own words. The model turns
those words into a PolicySpec exactly as it does for an uploaded PDF (precheck/agents/policy.py); plain Python evaluates cases.
This module only (1) holds and validates the input, (2) gives each item its public id AF/RD/EL/VR-nn, (3) lays the user's own
wording out as the text the compiler reads and as a clean generic PDF for people. It interprets nothing.
"""
import hashlib
import html
import io
import json
import re
from typing import Literal, Optional

import pymupdf
from pydantic import BaseModel, Field, field_validator, model_validator

from precheck.core.policy_spec import ID_PATTERN

MAX_ITEMS = 99          # ids are two digits
MAX_TEXT = 2000


def _clean(s: Optional[str]) -> str:
    return " ".join((s or "").split())[:MAX_TEXT]


class Header(BaseModel):
    title: str = ""
    lender: str = ""
    product: str = ""
    version_label: str = ""
    effective_date: str = ""     # shown as typed; the model reads it
    purpose: str = ""

    @field_validator("*", mode="before")
    @classmethod
    def _c(cls, v):
        return _clean(v) if isinstance(v, str) or v is None else v


class Definition(BaseModel):
    term: str
    meaning: str


class FormFieldIn(BaseModel):
    label: str                    # as printed on the form
    notes: str = ""               # optional extra description (what it holds, when it is filled)
    id: Optional[str] = None      # AF-nn, assigned by the app


class DocumentIn(BaseModel):
    name: str
    requirement: str              # in words
    id: Optional[str] = None      # RD-nn


class RuleIn(BaseModel):
    category: Literal["eligibility", "verification"] = "eligibility"
    text: str                     # in words
    evidence: str = ""            # optional hint: which documents it reads
    id: Optional[str] = None      # EL-nn / VR-nn


class PolicyInput(BaseModel):
    schema_version: int = 1
    header: Header = Field(default_factory=Header)
    definitions: list[Definition] = []
    form_fields: list[FormFieldIn] = []
    documents: list[DocumentIn] = []
    rules: list[RuleIn] = []

    @model_validator(mode="after")
    def _tidy(self):
        for d in self.definitions:
            d.term, d.meaning = _clean(d.term), _clean(d.meaning)
        for f in self.form_fields:
            f.label, f.notes = _clean(f.label), _clean(f.notes)
        for d in self.documents:
            d.name, d.requirement = _clean(d.name), _clean(d.requirement)
        for r in self.rules:
            r.text, r.evidence = _clean(r.text), _clean(r.evidence)
        self.definitions = [d for d in self.definitions if d.term or d.meaning]
        self.form_fields = [f for f in self.form_fields if f.label]
        self.documents = [d for d in self.documents if d.name or d.requirement]
        self.rules = [r for r in self.rules if r.text]
        return self


class InputError(ValueError):
    """The input cannot be turned into a policy; the message says which item and why."""


def _prefix(r: RuleIn) -> str:
    return "EL" if r.category == "eligibility" else "VR"


def assign_ids(p: PolicyInput) -> PolicyInput:
    """Give every item without an id the next free number of its series. Existing ids never change, so an edit
    does not renumber the other items (a deleted item leaves a gap)."""
    def fill(items, prefix_of):
        used: dict[str, set[int]] = {}
        for i in items:
            m = re.fullmatch(r"([A-Z]{2})-(\d{2})", i.id or "")
            if m:
                used.setdefault(m[1], set()).add(int(m[2]))
        for i in items:
            pre = prefix_of(i)
            if i.id and i.id.startswith(pre + "-") and re.fullmatch(r"[A-Z]{2}-\d{2}", i.id):
                continue
            n = next((k for k in range(1, MAX_ITEMS + 1) if k not in used.setdefault(pre, set())), None)
            if n is None:
                raise InputError(f"Too many items: at most {MAX_ITEMS} of each kind")
            used[pre].add(n)
            i.id = f"{pre}-{n:02d}"
    fill(p.form_fields, lambda i: "AF")
    fill(p.documents, lambda i: "RD")
    fill(p.rules, _prefix)
    return p


def validate(p: PolicyInput) -> PolicyInput:
    """Plain checks the model cannot be trusted with. Raises InputError naming the item."""
    if not p.header.title:
        raise InputError("Give the policy a title")
    if not p.rules and not p.form_fields and not p.documents:
        raise InputError("Add at least one form field, document or rule")
    where: list[tuple[str, str]] = []
    where += [("Header", v) for v in p.header.model_dump().values()]
    where += [(f"Definition '{d.term}'", d.term + " " + d.meaning) for d in p.definitions]
    where += [(f"Form field '{f.label}'", f.label + " " + f.notes) for f in p.form_fields]
    where += [(f"Document '{d.name}'", d.name + " " + d.requirement) for d in p.documents]
    where += [(f"Rule '{r.text[:40]}'", r.text + " " + r.evidence) for r in p.rules]
    for name, text in where:   # the ids belong to the app: a typed one would be read as another item
        if ID_PATTERN.search(text):
            raise InputError(f"{name}: do not type ids such as AF-01 or EL-02; Precheck numbers the items itself")
    for d in p.documents:
        if not d.name or not d.requirement:
            raise InputError(f"Document '{d.name or d.requirement[:30]}': give both a name and what is required")
    for d in p.definitions:
        if not d.term or not d.meaning:
            raise InputError(f"Definition '{d.term or d.meaning[:30]}': give both the term and its meaning")
    return p


def canonical(p: PolicyInput) -> str:
    return json.dumps(p.model_dump(), sort_keys=True, ensure_ascii=False)


def input_hash(p: PolicyInput) -> str:
    return hashlib.sha256(canonical(p).encode()).hexdigest()


# ---- layout: the user's words, nothing added except headings and ids ----

def to_text(p: PolicyInput) -> str:
    """The text the compiler reads (same shape as an uploaded policy: the ids are printed next to the user's sentences)."""
    h = p.header
    out = [" · ".join(x for x in (h.lender, h.product, h.title) if x) or h.title,
           " · ".join(x for x in (("Version " + h.version_label) if h.version_label else "", ("Effective " + h.effective_date) if h.effective_date else "") if x)]
    if h.purpose:
        out += ["1. Purpose and scope", h.purpose]
    if p.definitions:
        out += ["2. Definitions"] + [f"{d.term}: {d.meaning}" for d in p.definitions]
    if p.form_fields:
        out += ["3. Application form: required fields", "The form is complete only if every field below is filled in."]
        out += [f"{f.id} {f.label}" + (f" ({f.notes})" if f.notes else "") for f in p.form_fields]
    if p.documents:
        out += ["4. Required documents"] + [f"{d.id} {d.name}: {d.requirement}" for d in p.documents]
    for cat, title in (("eligibility", "5. Eligibility and credit rules"), ("verification", "6. Verification rules")):
        rs = [r for r in p.rules if r.category == cat]
        if rs:
            out += [title] + [f"{r.id} {r.text}" + (f" Evidence: {r.evidence}." if r.evidence else "") for r in rs]
    return "\n".join(x for x in out if x)


CSS = """body{font-family:sans-serif;font-size:10pt;line-height:1.4;color:#111}
h1{font-size:17pt;margin:0 0 2pt}h2{font-size:12pt;margin:14pt 0 4pt;border-bottom:1pt solid #999}
p.sub{color:#555;margin:0 0 8pt}table{width:100%;border-collapse:collapse}td{vertical-align:top;padding:3pt 4pt;border-bottom:.5pt solid #ccc}
td.id{width:52pt;font-weight:bold}"""


def _e(s: str) -> str:
    return html.escape(s, quote=True)


def to_html(p: PolicyInput) -> str:
    h = p.header
    b = [f"<h1>{_e(h.title)}</h1>"]
    sub = " · ".join(x for x in (h.lender, h.product, ("Version " + h.version_label) if h.version_label else "",
                                  ("Effective " + h.effective_date) if h.effective_date else "") if x)
    if sub:
        b.append(f"<p class='sub'>{_e(sub)}</p>")
    if h.purpose:
        b.append(f"<h2>Purpose and scope</h2><p>{_e(h.purpose)}</p>")
    if p.definitions:
        b.append("<h2>Definitions</h2><table>" + "".join(f"<tr><td class='id'>{_e(d.term)}</td><td>{_e(d.meaning)}</td></tr>" for d in p.definitions) + "</table>")
    if p.form_fields:
        b.append("<h2>Application form: required fields</h2><p>The form is complete only if every field below is filled in.</p><table>" + "".join(
            f"<tr><td class='id'>{f.id}</td><td>{_e(f.label)}{(' (' + _e(f.notes) + ')') if f.notes else ''}</td></tr>" for f in p.form_fields) + "</table>")
    if p.documents:
        b.append("<h2>Required documents</h2><table>" + "".join(
            f"<tr><td class='id'>{d.id}</td><td><b>{_e(d.name)}</b><br>{_e(d.requirement)}</td></tr>" for d in p.documents) + "</table>")
    for cat, title in (("eligibility", "Eligibility and credit rules"), ("verification", "Verification rules")):
        rs = [r for r in p.rules if r.category == cat]
        if rs:
            b.append(f"<h2>{title}</h2><table>" + "".join(
                f"<tr><td class='id'>{r.id}</td><td>{_e(r.text)}{('<br><i>Evidence: ' + _e(r.evidence) + '</i>') if r.evidence else ''}</td></tr>" for r in rs) + "</table>")
    return "".join(b)


def to_pdf(p: PolicyInput) -> bytes:
    """A clean generic policy document made from the user's own wording."""
    story = pymupdf.Story(html=to_html(p), user_css=CSS)
    out = io.BytesIO()
    w = pymupdf.DocumentWriter(out)
    page = pymupdf.paper_rect("a4")
    more = 1
    while more:
        dev = w.begin_page(page)
        more, _ = story.place(page + (54, 54, -54, -54))
        story.draw(dev)
        w.end_page()
    w.close()
    return out.getvalue()
