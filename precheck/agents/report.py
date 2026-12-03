"""Report agent (M5): results JSON -> self-contained HTML report for the underwriter.

The report is rendered ONLY from the exported results dict (the same object that is exported),
so the two can never disagree. `labels` (rule/field/document names from the policy) is display
text only; it never changes a result. No LLM. The report never recommends approval or decline.
"""
import html
import json
from pathlib import Path

TYPE = {"application_form": "Application form", "photo_id": "Photo ID", "proof_of_address": "Proof of address",
        "payslip": "Payslip", "bank_statement": "Bank statement", "employment_letter": "Employment letter",
        "other": "Other", "undetermined": "Could not decide"}
RES = {"satisfied": ("✓", "Satisfied", "ok"), "not_satisfied": ("✗", "Not satisfied", "bad"),
       "needs_review": ("?", "Needs review", "warn")}
RDS = {"present": ("✓", "Present", "ok"), "missing": ("✗", "Missing", "bad"), "out_of_date": ("✗", "Out of date", "bad"),
       "incomplete": ("!", "Incomplete", "warn"), "not_required": ("–", "Not required", "mute")}
FS = {"present": ("✓", "Present", "ok"), "missing": ("✗", "Missing", "bad"), "unreadable": ("?", "Unreadable", "warn")}
OWN = {"applicant": "Applicant", "someone_else": "Someone else", "unknown": "Unknown"}
REL = {"yes": "Yes", "no": "No", "unknown": "Unknown"}
LEG = {"yes": "Yes", "partly": "Partly", "no": "No"}

CSS = """body{font:15px/1.5 system-ui,sans-serif;max-width:1000px;margin:24px auto;padding:0 16px;color:#1a1a1a;background:#fff}
h1{font-size:24px;margin:0}h2{font-size:18px;margin:32px 0 8px;border-bottom:2px solid #ddd;padding-bottom:4px}
.sub{color:#555;margin:4px 0 16px}.note{background:#f3f5f8;border-left:4px solid #5a6b85;padding:8px 12px;margin:12px 0}
.cards{display:flex;flex-wrap:wrap;gap:10px;margin:12px 0}.card{border:1px solid #ccc;border-radius:8px;padding:8px 14px;min-width:130px}
.card b{display:block;font-size:22px}table{border-collapse:collapse;width:100%;margin:8px 0;font-size:14px;display:block;overflow-x:auto}
th,td{border:1px solid #ddd;padding:6px 8px;text-align:left;vertical-align:top}th{background:#f0f0f0}td:first-child{white-space:nowrap}
.chip{display:inline-block;border-radius:12px;padding:1px 9px;font-weight:600;font-size:13px;white-space:nowrap}
.ok{background:#dff3e3;color:#14602a}.bad{background:#fbdcdc;color:#8a1313}.warn{background:#fff0c9;color:#7a5200}.mute{background:#eee;color:#555}
.src{color:#444;font-size:13px}.calc{font-family:ui-monospace,monospace;font-size:13px;color:#333}
.rule{border:1px solid #ddd;border-radius:8px;padding:10px 14px;margin:10px 0;break-inside:avoid}.rule h3{margin:0 0 4px;font-size:15px}
ul{margin:4px 0;padding-left:20px}.foot{margin-top:32px;color:#555;font-size:13px}
@media print{body{margin:0}.card{break-inside:avoid}}"""


def e(x) -> str:
    return html.escape("" if x is None else str(x))


def chip(m, key):
    sym, text, cls = m[key]
    return f'<span class="chip {cls}">{sym} {text}</span>'


def src(s) -> str:
    return f'<span class="src">{e(s["file"])}, page {e(s["page"])}</span>'


def fmt_val(v):
    return f"{v:,.2f}" if isinstance(v, float) else e(v)


def render(r: dict, labels: dict | None = None) -> str:
    L = labels or {}
    rule_txt, field_txt, rd_txt = L.get("rules", {}), L.get("form_fields", {}), L.get("required_documents", {})
    s = r["summary"]
    attention = []
    for p in r["policy_results"]:
        if p["result"] != "satisfied":
            attention.append((p["rule_id"], f'{rule_txt.get(p["rule_id"], "Policy rule").rstrip(". ")}: {p["reason"] or ""}',
                              chip(RES, p["result"])))
    for d in r["required_documents"]:
        if d["status"] not in ("present", "not_required"):
            attention.append((d["id"], f'{rd_txt.get(d["id"], "Required document")}: {d["reason"] or ""}',
                              chip(RDS, d["status"])))
    for d in r.get("additional_documents", []):
        if d["status"] != "present":
            attention.append((d["id"], f'{d["name"]}: {d["reason"] or ""}', chip(RDS, d["status"])))
    for f in r["application_form"]["fields"]:
        if f["status"] != "present":
            attention.append((f["id"], f'Form field "{field_txt.get(f["id"], f["id"])}" is {f["status"]}', chip(FS, f["status"])))
    for d in r["documents"]:
        if d["relevant"] == "no":
            attention.append((d["file"], "Not relevant to this application (set aside)", chip({"n": ("–", "Not relevant", "mute")}, "n")))
        if d["duplicate_of"]:
            attention.append((d["file"], f'Duplicate of {d["duplicate_of"]}', chip({"n": ("–", "Duplicate", "mute")}, "n")))
        if d["complete"] != "yes" or d["legible"] != "yes":
            attention.append((d["file"], f'Legible: {LEG[d["legible"]]}; complete: {"yes" if d["complete"] == "yes" else "pages missing"}',
                              chip({"n": ("!", "Quality", "warn")}, "n")))
    o = [f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
         f'<title>Precheck report {e(r["case_id"])}</title><style>{CSS}</style></head><body>',
         f'<h1>Loan application precheck report</h1><p class="sub">Case {e(r["case_id"])} · Policy version {e(r["policy_version"])}</p>',
         '<div class="note">This report checks completeness and policy rules only. It does not approve or decline the application; '
         'the credit decision stays with the underwriter. Every finding cites the file and page it comes from.</div>']
    cards = [("Documents", s["documents"]), ("Not relevant", s["not_relevant"]),
             ("Form complete", "Yes" if s["form_complete"] else "No"),
             ("Required documents not met", s["required_documents_not_met"]),
             ("Rules not satisfied", s["rules_not_satisfied"]), ("Rules needing review", s["rules_needs_review"])]
    o.append('<div class="cards">' + "".join(f'<div class="card"><b>{e(v)}</b>{e(k)}</div>' for k, v in cards) + "</div>")

    o.append("<h2>Needs your attention</h2>")
    if attention:
        o.append("<table><tr><th>Item</th><th>Finding</th><th>Status</th></tr>" + "".join(
            f"<tr><td>{e(i)}</td><td>{e(t)}</td><td>{c}</td></tr>" for i, t, c in attention) + "</table>")
    else:
        o.append("<p>Nothing to flag: the pack is complete and every rule is satisfied.</p>")

    o.append("<h2>Policy rules</h2>")
    for p in r["policy_results"]:
        o.append(f'<div class="rule"><h3>{e(p["rule_id"])} {chip(RES, p["result"])}</h3>')
        if rule_txt.get(p["rule_id"]):
            o.append(f'<div>{e(rule_txt[p["rule_id"]])}</div>')
        if p["reason"]:
            o.append(f'<div><b>Why:</b> {e(p["reason"])}</div>')
        if p["calculation"]:
            o.append(f'<div class="calc">{e(p["calculation"])}</div>')
        if p["values"]:
            o.append("<ul>" + "".join(f'<li>{e(v["name"].replace("_", " "))}: <b>{fmt_val(v["value"])}</b> — {src(v["source"])}</li>'
                                      for v in p["values"]) + "</ul>")
        o.append("</div>")

    o.append("<h2>Required documents</h2><table><tr><th>ID</th><th>Document</th><th>Status</th><th>Satisfied by</th><th>Note</th></tr>")
    for d in r["required_documents"]:
        o.append(f'<tr><td>{e(d["id"])}</td><td>{e(rd_txt.get(d["id"], ""))}</td><td>{chip(RDS, d["status"])}</td>'
                 f'<td>{e(", ".join(d["satisfied_by"]) or "—")}</td><td>{e(d["reason"] or "")}</td></tr>')
    o.append("</table>")

    af = r["application_form"]
    o.append(f'<h2>Application form</h2><p>{e(af["file"] or "No application form found")} — '
             f'{"complete" if af["complete"] else "not complete"}</p>')
    if af["fields"]:
        o.append("<table><tr><th>ID</th><th>Field</th><th>Status</th><th>Value</th><th>Source</th></tr>")
        for f in af["fields"]:
            o.append(f'<tr><td>{e(f["id"])}</td><td>{e(field_txt.get(f["id"], ""))}</td><td>{chip(FS, f["status"])}</td>'
                     f'<td>{fmt_val(f["value"]) if f["value"] is not None else "—"}</td><td>{src(f["source"])}</td></tr>')
        o.append("</table>")

    if r.get("additional_fields"):
        o.append("<h2>Additional fields</h2><p class=\"sub\">Collected at the underwriter's request. No rule uses these values.</p>"
                 "<table><tr><th>ID</th><th>Field</th><th>Document type</th><th>Value</th><th>Source</th></tr>")
        for a in r["additional_fields"]:
            who = src(a["source"]) if a.get("source") else ('<span class="src">typed in by the underwriter</span>'
                                                           if a.get("entered_by_reviewer") else "—")
            o.append(f'<tr><td>{e(a["id"])}</td><td>{e(a["label"])}</td><td>{e(L.get("doc_types", {}).get(a["document_type"]) or TYPE.get(a["document_type"], a["document_type"]))}</td>'
                     f'<td>{fmt_val(a["value"]) if a.get("value") is not None else chip(FS, "missing")}</td><td>{who}</td></tr>')
        o.append("</table>")

    if r.get("additional_documents"):
        o.append("<h2>Additional documents</h2><p class=\"sub\">Required at the underwriter's request. No rule uses these.</p>"
                 "<table><tr><th>ID</th><th>Document</th><th>Status</th><th>Satisfied by</th><th>Note</th></tr>")
        for d in r["additional_documents"]:
            o.append(f'<tr><td>{e(d["id"])}</td><td>{e(d["name"])}</td><td>{chip(RDS, d["status"])}</td>'
                     f'<td>{e(", ".join(d["satisfied_by"]) or "—")}</td><td>{e(d["reason"] or "")}</td></tr>')
        o.append("</table>")

    o.append("<h2>What is in the pack</h2><table><tr><th>File</th><th>Type</th><th>Belongs to</th><th>Relevant</th>"
             "<th>Date / period</th><th>Issuer</th><th>Legible</th><th>Complete</th><th>Duplicate of</th></tr>")
    for d in r["documents"]:
        o.append(f'<tr><td>{e(d["file"])}</td><td>{e(L.get("type_of_file", {}).get(d["file"]) or TYPE[d["type"]])}</td><td>{e(OWN[d["belongs_to"]])}</td>'
                 f'<td>{e(REL[d["relevant"]])}</td><td>{e(d["date_or_period"] or "—")}</td><td>{e(d["issuer"] or "—")}</td>'
                 f'<td>{e(LEG[d["legible"]])}</td><td>{"Yes" if d["complete"] == "yes" else "Pages missing"}</td>'
                 f'<td>{e(d["duplicate_of"] or "—")}</td></tr>')
    o.append('</table><p class="foot">Generated from the case results file; the figures above are the same data.</p></body></html>')
    return "\n".join(o)


def labels_from_spec(spec, reviews=None) -> dict:
    names = {t.id: t.name for t in spec.all_doc_types()}
    return {"rules": {x.id: x.text for x in spec.rules}, "form_fields": {x.id: x.name for x in spec.form_fields},
            "required_documents": {x.id: x.name for x in spec.required_documents}, "doc_types": names,
            "type_of_file": {r.result.file: names[r.result.type] for r in reviews or [] if r.result.type in names}}


def write(results: dict, path: str | Path, labels: dict | None = None) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render(results, labels))
    return p


def run(results_path: str | Path, out_path: str | Path, labels=None):
    return write(json.loads(Path(results_path).read_text()), out_path, labels)
