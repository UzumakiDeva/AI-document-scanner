"""Underwriter web app: upload pack + policy, watch processing, read results/report, export.

Thin layer over `orchestrator.run_case`. No login, no scale/deploy concerns (out of scope).
Uploads are validated (PDF only, size/count caps, sanitised names); the report is served with a
locked-down CSP and is shown in a sandboxed iframe.
"""
import re
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from precheck.agents import orchestrator
from precheck.api import policies as policies_api

ROOT = Path(__file__).resolve().parents[2]
UPLOADS = Path("out/uploads")
MAX_FILE = 25 * 1024 * 1024
MAX_FILES = 40
ID_RE = re.compile(r"^c-[0-9a-f]{8}$")

app = FastAPI(title="Precheck")
app.include_router(policies_api.router)
pool = ThreadPoolExecutor(max_workers=2)
app.state.runner = orchestrator.run_case  # injectable for tests


def cases_dir() -> Path:
    return orchestrator.OUT


def _case(case_id: str) -> Path:
    if not ID_RE.match(case_id):
        raise HTTPException(404, "Unknown case")
    return cases_dir() / case_id


async def _save_pdf(up: UploadFile, dest: Path) -> None:
    data = await up.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise HTTPException(413, f"{up.filename} is larger than {MAX_FILE // 1024 // 1024} MB")
    if not data.startswith(b"%PDF"):
        raise HTTPException(400, f"{up.filename} is not a PDF file")
    dest.write_bytes(data)


def _safe_name(name: str, used: set) -> str:
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(name or "file.pdf").name) or "file.pdf"
    if not base.lower().endswith(".pdf"):
        base += ".pdf"
    stem, n, out = base[:-4], 1, base
    while out.lower() in used:
        n += 1
        out = f"{stem}_{n}.pdf"
    used.add(out.lower())
    return out


def _start(case_id: str, pack: Path, policy: Path) -> None:
    def job():
        try:
            app.state.runner(pack, policy, case_id=case_id)
        except Exception:
            pass  # run_case already recorded the failure in status.json

    # create status right away so the UI never sees "unknown case" between upload and first stage
    orchestrator.Status(case_id, cases_dir())
    pool.submit(job)


@app.post("/api/cases")
async def create_case(pack: list[UploadFile] = File(...), policy: UploadFile = File(...)):
    if not pack or len(pack) > MAX_FILES:
        raise HTTPException(400, f"Upload between 1 and {MAX_FILES} PDF files for the pack")
    case_id = "c-" + uuid.uuid4().hex[:8]
    d = UPLOADS / case_id
    (d / "pack").mkdir(parents=True)
    try:
        used: set = set()
        for up in pack:
            await _save_pdf(up, d / "pack" / _safe_name(up.filename, used))
        await _save_pdf(policy, d / "policy.pdf")
    except HTTPException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    _start(case_id, d / "pack", d / "policy.pdf")
    return {"case_id": case_id}


@app.post("/api/cases/{case_id}/rerun")
async def rerun(case_id: str, policy: UploadFile = File(...)):
    """Same pack, revised policy: a new case that reuses cached file readings."""
    _case(case_id)
    src = UPLOADS / case_id / "pack"
    if not src.exists():
        raise HTTPException(404, "The original pack is no longer available")
    new = "c-" + uuid.uuid4().hex[:8]
    d = UPLOADS / new
    d.mkdir(parents=True)
    try:
        await _save_pdf(policy, d / "policy.pdf")
    except HTTPException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    shutil.copytree(src, d / "pack")
    _start(new, d / "pack", d / "policy.pdf")
    return {"case_id": new, "rerun_of": case_id}


@app.get("/api/cases")
def list_cases():
    rows = []
    for p in cases_dir().glob("c-*/status.json"):
        s = orchestrator.read_status(p.parent.name, cases_dir())
        if s:
            rows.append({"case_id": s["case_id"], "state": s["state"], "started": s["started"]})
    return sorted(rows, key=lambda r: -r["started"])[:20]


@app.get("/api/cases/{case_id}/status")
def status(case_id: str):
    s = orchestrator.read_status(_case(case_id).name, cases_dir())
    if not s:
        raise HTTPException(404, "Unknown case")
    return s


def _file(case_id: str, name: str) -> Path:
    p = _case(case_id) / name
    if not p.exists():
        raise HTTPException(404, "Not available yet")
    return p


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
