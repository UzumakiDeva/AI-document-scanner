"""Underwriter web app: policy library, named cases with handling, results/report/export.

Thin layer over `case_store` (storage and handling) and `orchestrator.run_case` (the review).
No login, no scale/deploy concerns (out of scope). Uploads are validated (PDF only, size/count caps,
sanitised names); the report is served with a locked-down CSP.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from precheck.agents import orchestrator
from precheck.api import policies as policies_api
from precheck.core import additional, amendments
from precheck.core import case_store as cs
from precheck.core import policy_library as lib
from precheck.core import usage

ROOT = Path(__file__).resolve().parents[2]

app = FastAPI(title="Precheck")
app.include_router(policies_api.router)
pool = ThreadPoolExecutor(max_workers=2)


def _default_runner(pack, *, case_id, spec, out):
    return orchestrator.run_case(pack, None, case_id=case_id, spec=spec, out=out)


app.state.runner = _default_runner  # injectable for tests


def _call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except cs.CaseError as e:
        raise HTTPException(e.status, str(e))


def _read_uploads(files: list[UploadFile]) -> list[tuple[str, bytes]]:
    return [(f.filename or "file.pdf", f.file.read(cs.MAX_FILE + 1)) for f in files]


def _begin(case_id: str, policy_id: str | None = None) -> dict:
    return _call(cs.start, case_id, lambda *a, **k: app.state.runner(*a, **k), pool.submit, policy_id)


@app.post("/api/cases")
def create_case(name: str = Form(...), policy_id: str = Form(...), files: list[UploadFile] = File(...)):
    case_id = _call(cs.create, name, policy_id, _read_uploads(files))
    return _begin(case_id)


@app.get("/api/cases")
def list_cases(q: str | None = None, state: str | None = None):
    if state not in (None, "processing", "completed", "failed"):
        raise HTTPException(400, "state must be processing, completed or failed")
    return cs.list_cases(q, state)


@app.get("/api/cases/{case_id}")
def get_case(case_id: str):
    return _call(cs.get, case_id)


@app.patch("/api/cases/{case_id}")
def rename_case(case_id: str, body: dict = Body(...)):
    return _call(cs.rename, case_id, str(body.get("name", "")))


@app.delete("/api/cases/{case_id}")
def delete_case(case_id: str):
    _call(cs.delete, case_id)
    return {"deleted": case_id}


@app.post("/api/cases/{case_id}/files")
def add_files(case_id: str, files: list[UploadFile] = File(...)):
    return _call(cs.add_files, case_id, _read_uploads(files))


@app.delete("/api/cases/{case_id}/files/{filename}")
def remove_file(case_id: str, filename: str):
    return _call(cs.remove_file, case_id, filename)


@app.post("/api/cases/{case_id}/rerun")
def rerun(case_id: str, body: dict | None = Body(default=None)):
    """Re-run (also the retry of a failed case). Replaces the previous run; optional other saved policy."""
    return _begin(case_id, (body or {}).get("policy_id"))


def _policy(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except lib.PolicyError as e:
        raise HTTPException(e.status, str(e))


@app.get("/api/cases/{case_id}/additional-fields")
def additional_fields(case_id: str):
    """Fields the underwriter asked to collect (shared by the policy), new values the last run saw that nobody
    asked for (`proposed`), and the values typed in for this case."""
    d, pid = _call(cs.case_dir, case_id), _call(cs.policy_id, case_id)
    spec = _policy(lib.spec, pid)
    facts = {f.id: f.description for f in spec.facts}
    used_by = lambda fid: [r.id for r in spec.rules if fid in r.facts] + [m.id for m in spec.metrics if m.fact == fid]
    approved = [{**f, "fact": facts.get(f.get("fact_id")), "rules": used_by(f.get("fact_id")) if f.get("fact_id") else []}
                for f in _policy(amendments.load, pid)["extra_fields"]]
    proposed = [{**g, "fact_description": facts.get(g["fact"]), "rules": used_by(g["fact"])}
                for g in additional.proposals(d, pid)]
    return {"approved": approved, "proposed": proposed, "entered": additional.entered(d)}


@app.post("/api/cases/{case_id}/additional-fields")
def add_additional_field(case_id: str, body: dict = Body(...)):
    """Collect a field from now on, in every case of this policy. Takes effect at the next run (re-run the case)."""
    pid = _call(cs.policy_id, case_id)
    fact_id = body.get("fact_id") or None
    if fact_id is not None and fact_id not in _policy(lib.spec, pid).fact_ids_needed():
        raise HTTPException(400, "That value does not answer a fact the policy's rules use")
    return _policy(amendments.add_field, pid, str(body.get("label", "")), str(body.get("doc_type", "")),
                   str(body.get("description", "")), fact_id)


@app.post("/api/cases/{case_id}/additional-fields/ignore")
def ignore_additional_field(case_id: str, body: dict = Body(...)):
    k = str(body.get("key", ""))
    if "|" not in k or len(k) > 200:
        raise HTTPException(400, "Unknown proposal")
    _policy(amendments.ignore, _call(cs.policy_id, case_id), k)
    return {"ignored": k}


@app.put("/api/cases/{case_id}/additional-fields/{field_id}/value")
def enter_additional_value(case_id: str, field_id: str, body: dict = Body(...)):
    """The underwriter types a value in (an empty value removes it). Shown at the next run (re-run the case)."""
    d = _call(cs.case_dir, case_id)
    _call(cs._idle, case_id)
    if field_id not in {f["id"] for f in _policy(amendments.load, _call(cs.policy_id, case_id))["extra_fields"]}:
        raise HTTPException(404, "Unknown field")
    v = body.get("value")
    if v is not None and not isinstance(v, (str, int, float)):
        raise HTTPException(400, "The value must be text or a number")
    additional.set_entered(d, field_id, v)
    return {"id": field_id, "value": additional.entered(d).get(field_id)}


@app.get("/api/cases/{case_id}/additional-documents")
def additional_documents(case_id: str):
    """Document kinds the underwriter required (shared by the policy) and kinds the last review saw but nobody required."""
    d, pid = _call(cs.case_dir, case_id), _call(cs.policy_id, case_id)
    return {"approved": _policy(amendments.load, pid)["extra_documents"], "proposed": additional.document_proposals(d, pid)}


@app.post("/api/cases/{case_id}/additional-documents")
def add_additional_document(case_id: str, body: dict = Body(...)):
    """Require a document kind from now on, in every case of this policy. Takes effect at the next run."""
    pid = _call(cs.policy_id, case_id)
    m = body.get("max_age_months")
    return _policy(amendments.add_document, pid, str(body.get("name", "")), str(body.get("description", "")),
                   str(body.get("owner", "applicant")), bool(body.get("not_expired", False)), m)


@app.get("/api/cases/{case_id}/documents")
def documents(case_id: str):
    return _call(cs.documents, case_id)


@app.get("/api/cases/{case_id}/files/{filename}")
def view_file(case_id: str, filename: str):
    """The original PDF, shown inline by the viewer (the page is chosen in the URL: #page=N)."""
    return FileResponse(_call(cs.file_path, case_id, filename), media_type="application/pdf",
                        headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff",
                                 "Content-Security-Policy": "default-src 'none'; frame-ancestors 'self'"})


@app.post("/api/reset")
def reset(body: dict = Body(...)):
    """Delete all cases, policies and (optionally) saved readings. Needs {"confirm": "RESET"}."""
    if body.get("confirm") != "RESET":
        raise HTTPException(400, 'Send {"confirm": "RESET"} to remove all data')
    return _call(cs.reset_all, bool(body.get("clear_cache", True)))


@app.get("/api/usage")
def usage_overview():
    """Tokens by policy and by case, plus totals split by model and stage. Computed from each item's own
    folder, so a deleted policy or case no longer appears."""
    policies = [{"id": p["id"], "name": p["name"], "version": p["version"], "status": p["status"], "usage": p["usage"]}
                for p in lib.list_policies()]
    cases = [{"id": c["id"], "name": c["name"], "state": c["state"], "usage": usage.read_case(cs.case_dir(c["id"]))["lifetime"]}
             for c in cs.list_cases()]
    total = usage.empty_summary()
    for row in policies + cases:
        total = usage.merge(total, row["usage"])
    return {"total": total, "policies": policies, "cases": cases,
            "policies_total": _sum([p["usage"] for p in policies]), "cases_total": _sum([c["usage"] for c in cases])}


def _sum(rows: list[dict]) -> dict:
    t = usage.empty_summary()
    for r in rows:
        t = usage.merge(t, r)
    return t


@app.get("/api/cases/{case_id}/status")
def status(case_id: str):
    return _call(cs.get, case_id)["status"] or {}


def _file(case_id: str, name: str) -> Path:
    p = _call(cs.case_dir, case_id) / name
    if not p.exists():
        raise HTTPException(404, "Not available yet")
    return p


@app.get("/api/cases/{case_id}/stages")
def stages(case_id: str):
    """What each finished stage produced; empty until the first stage ends."""
    p = _call(cs.case_dir, case_id) / "stages.json"
    return FileResponse(p, media_type="application/json") if p.exists() else {"stages": []}


@app.get("/api/cases/{case_id}/results")
def results(case_id: str):
    return FileResponse(_file(case_id, "results.json"), media_type="application/json")


@app.get("/api/cases/{case_id}/export")
def export(case_id: str):
    return FileResponse(_file(case_id, "results.json"), media_type="application/json",
                        filename=f"{case_id}.json")


@app.get("/api/cases/{case_id}/report")
def report(case_id: str):
    return FileResponse(_file(case_id, "report.html"), media_type="text/html",
                        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'",
                                 "X-Content-Type-Options": "nosniff"})


@app.get("/", response_class=HTMLResponse)
def index():
    return (ROOT / "precheck" / "ui" / "index.html").read_text()


@app.middleware("http")
async def always_revalidate(request, call_next):
    """A re-run replaces results.json / stages.json in place and can finish within a second. Without this a browser may
    reuse the previous copy (heuristic caching from Last-Modified) and the case page keeps showing the old review."""
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-cache")  # revalidate every time; the ETag keeps it cheap
    return response


@app.exception_handler(Exception)
async def boom(request, exc):
    return JSONResponse({"detail": "Unexpected server error"}, status_code=500)
