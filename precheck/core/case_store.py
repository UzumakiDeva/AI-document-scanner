"""Case storage and handling. One folder per case under out/cases/<c-id>/:

  case.json   name, policy_id, created, updated, results_stale
  pack/*.pdf  the application documents
  status.json, results.json, report.html   the latest run (a re-run REPLACES it; there is no run history)

Operations: create, list/search, get, rename, add/remove files, re-run (same or another saved policy,
also the retry of a failed case), delete (permanent). Nothing here calls a model; the run is injected.
"""
import json
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from precheck.agents import orchestrator
from precheck.core import amendments
from precheck.core import policy_library as lib
from precheck.core import usage

ROOT = Path("out/cases")
MAX_FILE = 25 * 1024 * 1024
MAX_FILES = 40
ID_RE = re.compile(r"^c-[0-9a-f]{8}$")
RUN_FILES = ("status.json", "results.json", "report.html", "stages.json")

_running: set[str] = set()
_lock = threading.Lock()


class CaseError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def case_dir(case_id: str) -> Path:
    if not ID_RE.match(case_id) or not (ROOT / case_id / "case.json").exists():
        raise CaseError("Unknown case", 404)
    return ROOT / case_id


def _read(case_id: str) -> dict:
    return json.loads((case_dir(case_id) / "case.json").read_text())


def _write(case_id: str, data: dict) -> None:
    p = ROOT / case_id / "case.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(p)


def _write_new(case_id: str, data: dict) -> None:
    """Write case.json for a folder that has none yet (used by the migration)."""
    tmp = ROOT / case_id / "case.json.tmp"
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(ROOT / case_id / "case.json")


def is_running(case_id: str) -> bool:
    with _lock:
        return case_id in _running


def safe_name(name: str, used: set) -> str:
    base = re.sub(r"[^A-Za-z0-9._ -]", "_", Path(name or "file.pdf").name) or "file.pdf"
    if not base.lower().endswith(".pdf"):
        base += ".pdf"
    stem, n, out = base[:-4], 1, base
    while out.lower() in used:
        n += 1
        out = f"{stem}_{n}.pdf"
    used.add(out.lower())
    return out


def _check_pdf(filename: str, data: bytes) -> None:
    if len(data) > MAX_FILE:
        raise CaseError(f"{filename} is larger than {MAX_FILE // 1024 // 1024} MB", 413)
    if not data.startswith(b"%PDF"):
        raise CaseError(f"{filename} is not a PDF file")


def clean_name(name: str) -> str:
    name = " ".join((name or "").split())[:100]
    if not name:
        raise CaseError("Give the case a name")
    return name


def pack_files(case_id: str) -> list[dict]:
    pack = case_dir(case_id) / "pack"
    return [{"name": p.name, "size": p.stat().st_size} for p in sorted(pack.glob("*.pdf"), key=lambda p: p.name.lower())]


def _published_policy(policy_id: str) -> dict:
    m = lib.meta(policy_id)  # raises PolicyError(404) for an unknown policy
    if m["status"] != "published":
        raise CaseError("Choose a saved (published) policy")
    return m


def _policy_label(policy_id: str) -> dict:
    try:
        m = lib.meta(policy_id)
        return {"id": policy_id, "name": m["name"], "version": m["version"]}
    except lib.PolicyError:
        return {"id": policy_id, "name": "(policy removed)", "version": None}


def create(name: str, policy_id: str, files: list[tuple[str, bytes]]) -> str:
    name = clean_name(name)
    try:
        _published_policy(policy_id)
    except lib.PolicyError as e:
        raise CaseError(str(e), e.status)
    if not files or len(files) > MAX_FILES:
        raise CaseError(f"Add between 1 and {MAX_FILES} PDF files")
    for fn, data in files:
        _check_pdf(fn, data)
    case_id = "c-" + uuid.uuid4().hex[:8]
    d = ROOT / case_id
    (d / "pack").mkdir(parents=True)
    try:
        used: set = set()
        for fn, data in files:
            (d / "pack" / safe_name(fn, used)).write_bytes(data)
        now = time.time()
        _write(case_id, {"id": case_id, "name": name, "policy_id": policy_id, "created": now,
                         "updated": now, "results_stale": False})
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    return case_id


def _row(case_id: str) -> dict:
    c = _read(case_id)
    st = orchestrator.read_status(case_id, ROOT) or {}
    state = st.get("state", "not_started")
    if state == "processing" and not is_running(case_id):
        state = "failed"  # the server stopped mid-run; the case can be retried
    row = {"id": case_id, "name": c["name"], "policy": _policy_label(c["policy_id"]),
           "created": c["created"], "updated": c["updated"], "state": state,
           "results_stale": c.get("results_stale", False), "files": len(pack_files(case_id)),
           "error": st.get("error") if state == "failed" else None, "summary": None}
    rp = ROOT / case_id / "results.json"
    if state == "completed" and rp.exists():
        s = json.loads(rp.read_text())["summary"]
        row["summary"] = s
        row["needs_attention"] = bool(s["rules_not_satisfied"] or s["rules_needs_review"]
                                      or s["required_documents_not_met"] or not s["form_complete"])
    return row


def list_cases(q: str | None = None, state: str | None = None) -> list[dict]:
    rows = []
    for f in ROOT.glob("c-*/case.json"):
        if not ID_RE.match(f.parent.name):
            continue
        try:
            r = _row(f.parent.name)
        except (OSError, ValueError, KeyError):
            continue
        if q and q.strip().lower() not in r["name"].lower():
            continue
        if state and r["state"] != state:
            continue
        rows.append(r)
    return sorted(rows, key=lambda r: -r["created"])


def get(case_id: str) -> dict:
    row = _row(case_id)
    st = orchestrator.read_status(case_id, ROOT)
    return {**row, "documents": pack_files(case_id), "status": st, "usage": usage.read_case(case_dir(case_id))}


def rename(case_id: str, name: str) -> dict:
    c = _read(case_id)
    c.update(name=clean_name(name), updated=time.time())
    _write(case_id, c)
    return _row(case_id)


def policy_id(case_id: str) -> str:
    return _read(case_id)["policy_id"]


def _idle(case_id: str) -> None:
    if is_running(case_id):
        raise CaseError("This case is being processed; wait until it finishes", 409)


def add_files(case_id: str, files: list[tuple[str, bytes]]) -> dict:
    _idle(case_id)
    d = case_dir(case_id)
    have = {p.name.lower() for p in (d / "pack").glob("*.pdf")}
    if not files or len(have) + len(files) > MAX_FILES:
        raise CaseError(f"A case holds at most {MAX_FILES} files")
    for fn, data in files:
        _check_pdf(fn, data)
    used = set(have)
    for fn, data in files:
        (d / "pack" / safe_name(fn, used)).write_bytes(data)
    return _touch_stale(case_id)


def remove_file(case_id: str, filename: str) -> dict:
    _idle(case_id)
    pack = case_dir(case_id) / "pack"
    target = pack / Path(filename).name
    if Path(filename).name != filename or not target.is_file():
        raise CaseError("Unknown file", 404)
    if len(list(pack.glob("*.pdf"))) <= 1:
        raise CaseError("A case needs at least one file; delete the case instead")
    target.unlink()
    return _touch_stale(case_id)


def _touch_stale(case_id: str) -> dict:
    c = _read(case_id)
    c.update(results_stale=True, updated=time.time())
    _write(case_id, c)
    return _row(case_id)


def start(case_id: str, runner, submit, policy_id: str | None = None) -> dict:
    """(Re-)run the case. The new run replaces the previous one. `runner(pack, case_id=, spec=, out=)`,
    `submit(fn)` runs it in the background."""
    d = case_dir(case_id)
    with _lock:
        if case_id in _running:
            raise CaseError("This case is already being processed", 409)
        _running.add(case_id)
    try:
        c = _read(case_id)
        if policy_id and policy_id != c["policy_id"]:
            try:
                _published_policy(policy_id)
            except lib.PolicyError as e:
                raise CaseError(str(e), e.status)
            c["policy_id"] = policy_id
        try:
            spec = amendments.apply(lib.spec(c["policy_id"]), c["policy_id"])
        except lib.PolicyError:
            raise CaseError("The policy of this case no longer exists; choose another policy", 409)
        c.update(results_stale=False, updated=time.time())
        _write(case_id, c)
        for f in RUN_FILES:
            (d / f).unlink(missing_ok=True)
        orchestrator.Status(case_id, ROOT)  # visible as "processing" immediately
    except BaseException:
        with _lock:
            _running.discard(case_id)
        raise

    def job():
        try:
            runner(d / "pack", case_id=case_id, spec=spec, out=ROOT)
        except Exception:
            pass  # run_case already recorded the failure in status.json
        finally:
            with _lock:
                _running.discard(case_id)

    submit(job)
    return _row(case_id)


def delete(case_id: str) -> None:
    _idle(case_id)
    shutil.rmtree(case_dir(case_id))


def _page_count(path: Path) -> int | None:
    try:
        import pymupdf
        with pymupdf.open(str(path)) as doc:
            return None if doc.needs_pass else doc.page_count
    except Exception:
        return None


def _cited_pages(results: dict) -> dict[str, set]:
    """file -> pages that any finding cites (form fields and rule values)."""
    cited: dict[str, set] = {}
    srcs = [f.get("source") for f in results.get("application_form", {}).get("fields", [])]
    for r in results.get("policy_results", []):
        srcs += [v.get("source") for v in r.get("values", [])]
    for s in srcs:
        if s and s.get("file") and isinstance(s.get("page"), int):
            cited.setdefault(s["file"], set()).add(s["page"])
    return cited


def documents(case_id: str) -> list[dict]:
    """The case's files with page count and, once reviewed, what the system made of each one."""
    d = case_dir(case_id)
    rp = d / "results.json"
    res = json.loads(rp.read_text()) if rp.exists() else {}
    reviews = {x["file"]: x for x in res.get("documents", [])}
    cited = _cited_pages(res)
    out = []
    for f in pack_files(case_id):
        rv = reviews.get(f["name"])
        out.append({**f, "pages": _page_count(d / "pack" / f["name"]),
                    "review": rv, "cited_pages": sorted(cited.get(f["name"], []))})
    return out


def file_path(case_id: str, filename: str) -> Path:
    p = case_dir(case_id) / "pack" / filename
    if Path(filename).name != filename or p.suffix.lower() != ".pdf" or not p.is_file():
        raise CaseError("Unknown file", 404)
    return p


def reset_all(clear_cache: bool = True) -> dict:
    """Remove every case and saved policy (and, optionally, the saved readings) so the app starts empty.
    Permanent. Refused while any case is being processed."""
    with _lock:
        if _running:
            raise CaseError("A case is being processed; wait until it finishes", 409)
        removed = {"cases": len(list(ROOT.glob("c-*"))), "policies": len(list(lib.ROOT.glob("pl-*")))}
        targets = [ROOT, lib.ROOT, ROOT.parent / "uploads"] + ([Path(".cache")] if clear_cache else [])
        for t in targets:
            shutil.rmtree(t, ignore_errors=True)
    return {**removed, "cache_cleared": clear_cache}
