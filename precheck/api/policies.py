"""Policy library endpoints. Compiling a policy is one model call, so the upload request waits for it."""
from fastapi import APIRouter, Body, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from precheck.agents import policy as policy_agent
from precheck.core import policy_library as lib

router = APIRouter(prefix="/api/policies", tags=["policies"])
MAX_POLICY = 10 * 1024 * 1024


def _call(fn, *a):
    try:
        return fn(*a)
    except lib.PolicyError as e:
        raise HTTPException(e.status, str(e))


@router.get("")
def list_policies(status: str | None = None):
    if status not in (None, "draft", "published"):
        raise HTTPException(400, "status must be draft or published")
    return lib.list_policies(status)


def _compiler(request: Request):
    return getattr(request.app.state, "policy_compiler", None) or (lambda text, ledger: policy_agent.compile_policy(text, ledger=ledger, verify=True))


@router.post("/builder/estimate")
def builder_estimate(body: dict = Body(...)):
    """What compiling the typed policy will cost, before the user commits to it."""
    return _call(lib.estimate, body.get("input") or {})


@router.post("/builder")
def builder_create(request: Request, body: dict = Body(...)):
    m = _call(lib.create_from_input, body.get("input") or {}, str(body.get("name", "")), _compiler(request))
    return _call(lib.describe, m["id"])


@router.get("/{policy_id}/input")
def builder_input(policy_id: str):
    return _call(lib.input_of, policy_id)


@router.put("/{policy_id}/input")
def builder_update(request: Request, policy_id: str, body: dict = Body(...)):
    _call(lib.update_input, policy_id, body.get("input") or {}, _compiler(request), body.get("name"))
    return _call(lib.describe, policy_id)


@router.post("/{policy_id}/edit")
def builder_edit(request: Request, policy_id: str):
    m = _call(lib.clone_to_draft, policy_id, _compiler(request))
    return _call(lib.describe, m["id"])


@router.post("")
def upload(request: Request, file: UploadFile = File(...), name: str = Form(...)):
    data = file.file.read(MAX_POLICY + 1)
    if len(data) > MAX_POLICY:
        raise HTTPException(413, "The policy file is larger than 10 MB")
    if not data.startswith(b"%PDF"):
        raise HTTPException(400, "The policy must be a PDF file")
    m = _call(lib.create, data, name, _compiler(request))
    return _call(lib.describe, m["id"])


@router.get("/{policy_id}")
def get_policy(policy_id: str):
    return _call(lib.describe, policy_id)


@router.get("/{policy_id}/pdf")
def get_pdf(policy_id: str):
    return FileResponse(_call(lib.pdf_path, policy_id), media_type="application/pdf",
                        headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"})


@router.post("/{policy_id}/publish")
def publish(policy_id: str):
    _call(lib.publish, policy_id)
    return _call(lib.describe, policy_id)


@router.delete("/{policy_id}")
def delete(policy_id: str):
    _call(lib.delete, policy_id)
    return {"deleted": policy_id}
