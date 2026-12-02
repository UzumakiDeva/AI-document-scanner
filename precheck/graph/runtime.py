"""Run-time pieces shared by the legacy orchestrator and the graph: case status, the failure type,
the call budget/degradation guard and per-stage bookkeeping. Moved here unchanged from orchestrator.py."""
import json
import threading
import time
from pathlib import Path

from precheck.core import stage_outputs as so
from precheck.core.llm import BudgetExceeded, Ledger
from precheck.core.models import Summary


class CaseFailed(RuntimeError):
    def __init__(self, message: str = "", resumable: bool = True):
        super().__init__(message)
        self.resumable = resumable  # False: finished stages hold tainted results, a retry must start over


class Status:
    def __init__(self, case_id: str, out: Path):
        self.path = out / case_id / "status.json"
        self.d = {"case_id": case_id, "state": "processing", "stage": None, "stages_done": [], "error": None,
                  "warnings": [], "started": time.time(), "finished": None, "cost": {}}
        self.save()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, indent=1))
        tmp.replace(self.path)  # atomic: the UI never reads half a file

    def stage(self, name):
        if self.d["stage"]:
            self.d["stages_done"].append(self.d["stage"])
        self.d["stage"] = name
        self.save()


def read_status(case_id: str, out: Path = Path("out/cases")) -> dict | None:
    p = out / case_id / "status.json"
    return json.loads(p.read_text()) if p.exists() else None


def summarize(documents, form_, required, results) -> Summary:
    return Summary(documents=len(documents), not_relevant=sum(d.relevant == "no" for d in documents),
                   form_complete=form_.complete,
                   required_documents_not_met=sum(r.status not in ("present", "not_required") for r in required),
                   rules_not_satisfied=sum(r.result == "not_satisfied" for r in results),
                   rules_needs_review=sum(r.result == "needs_review" for r in results))


def cost_of(l: Ledger) -> dict:
    return {"llm_calls": l.calls, "input_tokens": l.input_tokens, "output_tokens": l.output_tokens,
            "cached_input_tokens": l.cached_input_tokens, "by_agent": l.by_agent}


class Run:
    """Everything one run needs besides the graph state: status, ledger, budget, injected model functions."""

    def __init__(self, case_id: str, out: Path, status: Status, ledger: Ledger, *, max_calls, llm, vision,
                 policy_client=None):
        self.case_id, self.out, self.st, self.ledger = case_id, out, status, ledger
        self.max_calls, self.llm_fn, self.vision_fn, self.policy_client = max_calls, llm, vision, policy_client
        self.n = {"tried": 0, "ok": 0, "failed": 0}  # budget and health, independent of the backend
        self.lock = threading.Lock()
        self.trace_parent = None  # the case's span; stage spans hang under it
        self.mark = {"t": time.time(), "calls": 0, "in": 0, "out": 0, "w": 0}

    @property
    def case_dir(self) -> Path:
        return self.out / self.case_id

    def guard(self, fn):  # degrade a failing LLM call to an empty answer instead of failing the case
        def wrapped(**kw):
            try:
                with self.lock:
                    if self.max_calls is not None and self.n["tried"] >= self.max_calls:
                        raise BudgetExceeded(f"call budget {self.max_calls} reached")
                    self.n["tried"] += 1
                r = fn(**kw)
                with self.lock:
                    self.n["ok"] += 1
                return r
            except BudgetExceeded as e:
                self.st.d["warnings"].append(f"LLM budget reached ({e}); remaining items left for review")
            except Exception as e:
                with self.lock:
                    self.n["failed"] += 1
                self.st.d["warnings"].append(f"{kw.get('agent', 'llm')} call failed: {type(e).__name__}: {str(e)[:160]}")
            return {}
        return wrapped

    def llm(self):
        return self.guard(self.llm_fn)

    def vision(self):
        return self.guard(self.vision_fn)

    def begin(self, stage: str) -> None:
        self.st.stage(stage)
        l = self.ledger
        self.mark = {"t": time.time(), "calls": l.calls, "in": l.input_tokens, "out": l.output_tokens,
                     "w": len(self.st.d["warnings"])}

    def _entry(self, stage, status, summary, error=None) -> dict:
        l, m = self.ledger, self.mark
        return so.entry(stage, status, summary, time.time() - m["t"], l.calls - m["calls"],
                        l.input_tokens - m["in"], l.output_tokens - m["out"], self.st.d["warnings"][m["w"]:],
                        error=error)

    def delta(self) -> dict:
        """Cost of the stage so far, as safe numbers for the stage span."""
        l, m = self.ledger, self.mark
        return {"seconds": round(time.time() - m["t"], 2), "model_calls": l.calls - m["calls"],
                "tokens_in": l.input_tokens - m["in"], "tokens_out": l.output_tokens - m["out"],
                "warnings": len(self.st.d["warnings"]) - m["w"]}

    def done(self, stage: str, summary: dict) -> dict:
        """Save this stage's output for the UI; never allowed to affect the case. Returns the stage entry."""
        e = self._entry(stage, "done", summary)
        try:
            so.record(self.case_dir, e)
        except Exception as ex:
            self.st.d["warnings"].append(f"stage output not saved ({stage}): {type(ex).__name__}")
        return e

    def fail(self, stage: str, error: Exception) -> None:
        try:  # keep what finished, and show where it stopped
            so.record(self.case_dir, self._entry(stage, "failed", None, error=str(error)[:300]))
        except Exception:
            pass

    def restore(self, entries: list[dict]) -> None:
        """Resuming after a failure: show the stages that already finished as done."""
        for e in entries:
            self.st.d["stages_done"].append(e["stage"])
            try:
                so.record(self.case_dir, e)
            except Exception:
                pass
        self.st.save()
