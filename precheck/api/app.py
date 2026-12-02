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


@app.exception_handler(Exception)
async def boom(request, exc):
    return JSONResponse({"detail": "Unexpected server error"}, status_code=500)
