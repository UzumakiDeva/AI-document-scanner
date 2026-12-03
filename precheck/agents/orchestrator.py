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
import hashlib
import json
import os
import time
import uuid
from pathlib import Path

from precheck.agents import explain, export, extraction, form, ingest, policy, report, rules
from precheck.agents.doc_review import review_pack
from precheck.core.llm import BudgetExceeded, Ledger, complete_json, complete_json_vision
from precheck.graph.runtime import CaseFailed, Run, Status, cost_of, read_status, summarize  # noqa: F401 (re-exported)
from precheck.core import stage_outputs as so
from precheck.core import additional, amendments, tracing, usage
from precheck.core.models import CaseResults
from precheck.core.policy_spec import PolicySpec

OUT = Path("out/cases")
STAGES = ["ingest", "policy", "doc_review", "extraction", "form", "rules", "export", "report"]


def run_case_legacy(pack_dir: str | Path, policy_pdf: str | Path | None = None, *, case_id: str | None = None,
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
        tracing.add_metadata(case_id=case_id, policy_version=spec.policy_version, policy_source=how)

        st.stage("doc_review")
        reviews = review_pack(docs, pack_dir, ledger, llm=guard(llm), vision=guard(vision), types=spec.all_doc_types(),
                              discover=amendments.discovering(spec), ignored=set(spec.ignored_fields))
        try:
            additional.write_proposed_documents(reviews, out / case_id)
        except Exception:
            pass
        done("doc_review", so.doc_review(reviews))
        st.stage("extraction")
        store = extraction.extract(spec, reviews, docs, pack_dir, ledger, llm=guard(llm), vision=guard(vision))
        try:
            additional.write_proposed(store, out / case_id)
        except Exception:
            pass
        if n["failed"] and not n["ok"]:
            raise CaseFailed("The language model could not be reached; nothing was reviewed. " + (
                st.d["warnings"][0] if st.d["warnings"] else ""))
        done("extraction", so.extraction(store))
        st.stage("form")
        form_, required = form.run(spec, reviews, store, docs)
        try:  # AI-written reasons for unmet documents; guarded, falls back to the system's own wording
            required, notes = explain.explain(spec, reviews, required, form.submission_date(store, spec), ledger, guard(llm))
            st.d["warnings"] += notes
        except Exception as e:
            st.d["warnings"].append(f"explain skipped: {type(e).__name__}")
        done("form", so.form(form_, required))
        st.stage("rules")
        results = rules.run(spec, store)
        done("rules", so.rules(results))

        case = CaseResults(case_id=case_id, policy_version=spec.policy_version,
                           summary=summarize([r.result for r in reviews], form_, required, results),
                           documents=[r.result for r in reviews], application_form=form_,
                           required_documents=required, policy_results=results,
                           additional_fields=additional.build(spec, store, out / case_id),
                           additional_documents=additional.build_documents(spec, reviews, form.submission_date(store, spec)))
        st.stage("export")
        export.write(case, out / case_id / "results.json")
        done("export", so.export(case))
        st.stage("report")
        # rendered from the exported dict, so report and results.json always agree
        report.write(export.to_dict(case), out / case_id / "report.html", report.labels_from_spec(spec, reviews))
        done("report", so.report())
        usage.append_case(out / case_id, st.d["started"], ledger.events, ledger.reused, ledger.saved, ledger.saved_unknown)
        st.d.update(state="completed", finished=time.time(), cost=cost_of(ledger))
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
        st.d.update(state="failed", finished=time.time(), cost=cost_of(ledger),
                    error=str(e) if isinstance(e, CaseFailed) else f"Unexpected error: {type(e).__name__}: {e}")
        st.save()
        raise


def _thread_key(pack_dir: Path, spec: PolicySpec | None, policy_pdf) -> str:
    """Identity of a run's inputs. Same pack + same policy = the same graph thread, so a retry can resume."""
    h = hashlib.sha256()
    for p in sorted(Path(pack_dir).glob("*.pdf")):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    h.update(spec.model_dump_json().encode() if spec is not None else Path(policy_pdf).read_bytes() if policy_pdf else b"")
    return h.hexdigest()[:16]


@tracing.traceable(run_type="chain", name="precheck_case", process_inputs=tracing.mask_case_inputs,
                   process_outputs=tracing.mask_case_outputs)
def _run_case_traced(pack_dir: str | Path, policy_pdf: str | Path | None = None, *, case_id: str | None = None,
                     spec: PolicySpec | None = None, out: Path = OUT, max_calls: int | None = 40,
                     llm=complete_json, vision=complete_json_vision, policy_client=None) -> CaseResults:
    """Run the full pipeline as a LangGraph graph. Writes status.json, stages.json and results.json under
    out/<case_id>/. PRECHECK_ENGINE=legacy runs the previous hand-written loop instead (kept for parity checks).

    A failed run keeps its checkpoint; running the same pack and policy again resumes at the stage that failed."""
    if os.getenv("PRECHECK_ENGINE", "graph") == "legacy":
        return run_case_legacy(pack_dir, policy_pdf, case_id=case_id, spec=spec, out=out, max_calls=max_calls,
                               llm=llm, vision=vision, policy_client=policy_client)
    from precheck.graph.build import build, open_checkpointer

    out = Path(out).resolve()  # fixed now: a run that outlives a change of working directory keeps writing to its own case
    case_id = case_id or "c-" + uuid.uuid4().hex[:4]
    st, ledger = Status(case_id, out), Ledger()
    run = Run(case_id, out, st, ledger, max_calls=max_calls, llm=llm, vision=vision, policy_client=policy_client)
    run.trace_parent = tracing.current_run()
    saver, conn = open_checkpointer(out / case_id / "checkpoints.sqlite")  # per case: no cross-case lock contention, removed with the case
    thread = f"{case_id}:" + (_thread_key(pack_dir, spec, policy_pdf) if Path(pack_dir).is_dir() else "none")
    cfg = {"configurable": {"thread_id": thread, "run": run}}
    try:
        graph = build(saver)
        snap = graph.get_state(cfg)
        if snap.next and snap.values:  # an earlier run of these exact inputs stopped part-way: continue it
            run.restore(snap.values.get("stage_log", []))
            first = None
        else:
            saver.delete_thread(thread)
            first = {"pack_dir": str(pack_dir), "policy_pdf": str(policy_pdf) if policy_pdf else None,
                     "spec": spec, "stage_log": []}
        with tracing.untraced():  # see tracing.untraced: stages open their own masked spans
            case = graph.invoke(first, cfg)["case"]
        saver.delete_thread(thread)  # nothing left to resume (done before "completed" is shown)
        usage.append_case(out / case_id, st.d["started"], ledger.events, ledger.reused, ledger.saved,
                          ledger.saved_unknown)
        st.d.update(state="completed", finished=time.time(), cost=cost_of(ledger))
        st.stage("done")
        st.save()
        return case
    except Exception as e:
        if isinstance(e, CaseFailed) and not e.resumable:
            saver.delete_thread(thread)
        usage.append_case(out / case_id, st.d["started"], ledger.events, ledger.reused, ledger.saved,
                          ledger.saved_unknown)
        st.d.update(state="failed", finished=time.time(), cost=cost_of(ledger),
                    error=str(e) if isinstance(e, CaseFailed) else f"Unexpected error: {type(e).__name__}: {e}")
        st.save()
        raise
    finally:
        conn.close()


def run_case(*args, **kw) -> CaseResults:
    """Public entry point: same arguments as `_run_case_traced`. All tracing goes through the masking client."""
    with tracing.context():
        return _run_case_traced(*args, **kw)


def run(pack_dir, policy_pdf, **kw):
    return run_case(pack_dir, policy_pdf, **kw)
