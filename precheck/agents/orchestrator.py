"""Orchestrator: one case = one pack + one policy -> CaseResults, with visible status and a cost guard.

Stages: ingest -> policy -> doc_review -> extraction -> form -> rules -> export. Status is persisted
to out/cases/<case_id>/status.json after every stage so the UI can show processing / completed / failed.

Failure policy (a wrong answer costs more than needs_review):
  * an LLM call that fails or exceeds the call budget degrades that item (undetermined / fact absent,
    which the rules turn into needs_review) and is recorded under `warnings`;
  * if NO model call succeeded at all (not logged in, offline) the case FAILS loudly, not silently empty;
  * a policy that cannot be compiled reliably FAILS the case (no guessed policy).
Caching: policy spec by policy hash, per-file reading by file hash, so re-running the same pack
under a revised policy re-pays only for what changed.
"""
import json
import time
import uuid
from pathlib import Path

from precheck.agents import export, extraction, form, ingest, policy, report, rules
from precheck.agents.doc_review import review_pack
from precheck.core.llm import BudgetExceeded, Ledger, complete_json, complete_json_vision
from precheck.core import stage_outputs as so
from precheck.core import usage
from precheck.core.models import CaseResults, Summary
from precheck.core.policy_spec import PolicySpec

OUT = Path("out/cases")
STAGES = ["ingest", "policy", "doc_review", "extraction", "form", "rules", "export", "report"]


class CaseFailed(RuntimeError):
    pass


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


def read_status(case_id: str, out: Path = OUT) -> dict | None:
    p = out / case_id / "status.json"
    return json.loads(p.read_text()) if p.exists() else None


def summarize(documents, form_, required, results) -> Summary:
    return Summary(documents=len(documents), not_relevant=sum(d.relevant == "no" for d in documents),
                   form_complete=form_.complete,
                   required_documents_not_met=sum(r.status not in ("present", "not_required") for r in required),
                   rules_not_satisfied=sum(r.result == "not_satisfied" for r in results),
                   rules_needs_review=sum(r.result == "needs_review" for r in results))


def run_case(pack_dir: str | Path, policy_pdf: str | Path | None = None, *, case_id: str | None = None,
             spec: PolicySpec | None = None, out: Path = OUT, max_calls: int | None = 40,
             llm=complete_json, vision=complete_json_vision, policy_client=None) -> CaseResults:
    """Run the full pipeline. Writes status.json and results.json under out/<case_id>/."""
    case_id = case_id or "c-" + uuid.uuid4().hex[:4]
    st, ledger = Status(case_id, out), Ledger()
    n = {"tried": 0, "ok": 0, "failed": 0}  # budget and health are counted here, independent of the backend

    def guard(fn):  # degrade a failing LLM call to an empty answer instead of failing the case
        def wrapped(**kw):
            try:
                if max_calls is not None and n["tried"] >= max_calls:
                    raise BudgetExceeded(f"call budget {max_calls} reached")
                n["tried"] += 1
                r = fn(**kw)
                n["ok"] += 1
                return r
            except BudgetExceeded as e:
                st.d["warnings"].append(f"LLM budget reached ({e}); remaining items left for review")
            except Exception as e:
                n["failed"] += 1
                st.d["warnings"].append(f"{kw.get('agent', 'llm')} call failed: {type(e).__name__}: {str(e)[:160]}")
            return {}
        return wrapped

    mark = {"t": time.time(), "calls": 0, "in": 0, "out": 0, "w": 0}

    def done(stage, summary):  # save this stage's output for the UI; never allowed to affect the case
        try:
            so.record(out / case_id, so.entry(stage, "done", summary, time.time() - mark["t"],
                                              ledger.calls - mark["calls"], ledger.input_tokens - mark["in"],
                                              ledger.output_tokens - mark["out"], st.d["warnings"][mark["w"]:]))
        except Exception as e:
            st.d["warnings"].append(f"stage output not saved ({stage}): {type(e).__name__}")
        mark.update(t=time.time(), calls=ledger.calls, **{"in": ledger.input_tokens, "out": ledger.output_tokens},
                    w=len(st.d["warnings"]))

    try:
        pack_dir = Path(pack_dir)
        st.stage("ingest")
        docs = ingest.ingest_pack(pack_dir)
        if not docs:
            raise CaseFailed("The pack contains no PDF files")
        done("ingest", so.ingest(docs))

        st.stage("policy")
        how = "saved policy"
        if spec is None:
            if policy_pdf is None:
                raise CaseFailed("No policy supplied")
            try:
                spec = policy.compile_policy(policy.policy_text(policy_pdf), ledger=ledger, client=policy_client)
            except policy.PolicyCompileError as e:
                raise CaseFailed(f"The policy could not be read reliably: {e}")
            how = "cache" if ledger.reused.get("policy") else "compiled"
        done("policy", so.policy(spec, how))

        st.stage("doc_review")
        reviews = review_pack(docs, pack_dir, ledger, llm=guard(llm), vision=guard(vision))
        done("doc_review", so.doc_review(reviews))
        st.stage("extraction")
        store = extraction.extract(spec, reviews, docs, pack_dir, ledger, llm=guard(llm), vision=guard(vision))
        if n["failed"] and not n["ok"]:
            raise CaseFailed("The language model could not be reached; nothing was reviewed. " + (
                st.d["warnings"][0] if st.d["warnings"] else ""))
        done("extraction", so.extraction(store))
        st.stage("form")
        form_, required = form.run(spec, reviews, store, docs)
        done("form", so.form(form_, required))
        st.stage("rules")
        results = rules.run(spec, store)
        done("rules", so.rules(results))

        case = CaseResults(case_id=case_id, policy_version=spec.policy_version,
                           summary=summarize([r.result for r in reviews], form_, required, results),
                           documents=[r.result for r in reviews], application_form=form_,
                           required_documents=required, policy_results=results)
        st.stage("export")
        export.write(case, out / case_id / "results.json")
        done("export", so.export(case))
        st.stage("report")
        # rendered from the exported dict, so report and results.json always agree
        report.write(export.to_dict(case), out / case_id / "report.html", report.labels_from_spec(spec))
        done("report", so.report())
        usage.append_case(out / case_id, st.d["started"], ledger.events, ledger.reused, ledger.saved, ledger.saved_unknown)
        st.d.update(state="completed", finished=time.time(), cost=_cost(ledger))
        st.stage("done")
        st.save()
        return case
    except Exception as e:
        try:  # keep what finished, and show where it stopped
            so.record(out / case_id, so.entry(st.d["stage"] or "ingest", "failed", None, time.time() - mark["t"],
                                              ledger.calls - mark["calls"], ledger.input_tokens - mark["in"],
                                              ledger.output_tokens - mark["out"], st.d["warnings"][mark["w"]:],
                                              error=str(e)[:300]))
        except Exception:
            pass
        usage.append_case(out / case_id, st.d["started"], ledger.events, ledger.reused, ledger.saved, ledger.saved_unknown)
        st.d.update(state="failed", finished=time.time(), cost=_cost(ledger),
                    error=str(e) if isinstance(e, CaseFailed) else f"Unexpected error: {type(e).__name__}: {e}")
        st.save()
        raise


def _cost(l: Ledger) -> dict:
    return {"llm_calls": l.calls, "input_tokens": l.input_tokens, "output_tokens": l.output_tokens,
            "cached_input_tokens": l.cached_input_tokens, "by_agent": l.by_agent}


def run(pack_dir, policy_pdf, **kw):
    return run_case(pack_dir, policy_pdf, **kw)
