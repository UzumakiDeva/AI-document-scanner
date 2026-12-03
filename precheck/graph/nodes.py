"""Graph nodes: thin wrappers around the existing stage code. All judgement stays in those functions
(rules, form and export remain plain deterministic code, never model calls)."""
from pathlib import Path

from langchain_core.runnables import RunnableConfig

from precheck.agents import explain, export, extraction, form, ingest, policy, report, rules
from precheck.agents.doc_review import review_pack
from precheck.core import additional, amendments
from precheck.core import stage_outputs as so
from precheck.core import tracing
from precheck.core.models import CaseResults
from precheck.graph.runtime import CaseFailed, Run, summarize


def stage(name: str):
    """Wrap a node `fn(state, run) -> (update, summary)`: status/stage bookkeeping, failure record, stage log."""
    def deco(fn):
        def node(state, config: RunnableConfig):
            run: Run = config["configurable"]["run"]
            run.begin(name)
            try:
                with tracing.stage_span(name, run.trace_parent, state) as span:
                    update, summary = fn(state, run)
                    span.update(tracing.stage_metrics(name, summary), **run.delta(), **tracing.stage_payload(update, summary))
            except Exception as e:
                run.fail(name, e)
                raise  # the checkpoint keeps every stage that finished; the run records the failure
            return {**update, "stage_log": [run.done(name, summary)]}
        node.__name__ = fn.__name__  # no functools.wraps: langgraph must see (state, config), not fn's signature
        return node
    return deco


@stage("ingest")
def ingest_node(state, run: Run):
    docs = ingest.ingest_pack(Path(state["pack_dir"]))
    if not docs:
        raise CaseFailed("The pack contains no PDF files")
    return {"docs": docs}, so.ingest(docs)


@stage("policy")
def policy_node(state, run: Run):
    spec, how = state.get("spec"), "saved policy"
    if spec is None:
        if not state.get("policy_pdf"):
            raise CaseFailed("No policy supplied")
        try:
            spec = policy.compile_policy(policy.policy_text(state["policy_pdf"]), ledger=run.ledger,
                                         client=run.policy_client)
        except policy.PolicyCompileError as e:
            raise CaseFailed(f"The policy could not be read reliably: {e}")
        how = "cache" if run.ledger.reused.get("policy") else "compiled"
    return {"spec": spec}, so.policy(spec, how)


@stage("doc_review")
def doc_review_node(state, run: Run):
    spec = state["spec"]
    reviews = review_pack(state["docs"], Path(state["pack_dir"]), run.ledger, llm=run.llm(), vision=run.vision(),
                          types=spec.all_doc_types(), discover=amendments.discovering(spec), ignored=set(spec.ignored_fields))
    try:  # offered to the underwriter; must never affect the case
        additional.write_proposed_documents(reviews, run.case_dir)
    except Exception as ex:
        run.st.d["warnings"].append(f"proposed documents not saved: {type(ex).__name__}")
    return {"reviews": reviews}, so.doc_review(reviews)


@stage("extraction")
def extraction_node(state, run: Run):
    store = extraction.extract(state["spec"], state["reviews"], state["docs"], Path(state["pack_dir"]), run.ledger,
                               llm=run.llm(), vision=run.vision())
    if run.n["failed"] and not run.n["ok"]:
        # the readings made so far are empty answers, so a resume must not reuse them
        raise CaseFailed("The language model could not be reached; nothing was reviewed. " + (
            run.st.d["warnings"][0] if run.st.d["warnings"] else ""), resumable=False)
    try:  # offered to the underwriter; must never affect the case
        additional.write_proposed(store, run.case_dir)
    except Exception as ex:
        run.st.d["warnings"].append(f"proposed fields not saved: {type(ex).__name__}")
    return {"store": store}, so.extraction(store)


@stage("form")
def form_node(state, run: Run):
    spec, reviews, store = state["spec"], state["reviews"], state["store"]
    form_, required = form.run(spec, reviews, store, state["docs"])
    try:  # AI-written reasons for unmet documents; guarded, falls back to the system's own wording
        required, notes = explain.explain(spec, reviews, required, form.submission_date(store, spec), run.ledger,
                                          run.llm())
        run.st.d["warnings"] += notes
    except Exception as e:
        run.st.d["warnings"].append(f"explain skipped: {type(e).__name__}")
    return {"application_form": form_, "required": required}, so.form(form_, required)


@stage("rules")
def rules_node(state, run: Run):
    results = rules.run(state["spec"], state["store"])
    return {"policy_results": results}, so.rules(results)


@stage("export")
def export_node(state, run: Run):
    spec, reviews = state["spec"], state["reviews"]
    extra = additional.build(spec, state["store"], run.case_dir)
    extra_docs = additional.build_documents(spec, reviews, form.submission_date(state["store"], spec))
    case = CaseResults(additional_fields=extra, additional_documents=extra_docs, case_id=run.case_id, policy_version=spec.policy_version,
                       summary=summarize([r.result for r in reviews], state["application_form"], state["required"],
                                         state["policy_results"]),
                       documents=[r.result for r in reviews], application_form=state["application_form"],
                       required_documents=state["required"], policy_results=state["policy_results"])
    export.write(case, run.case_dir / "results.json")
    return {"case": case}, so.export(case)


@stage("report")
def report_node(state, run: Run):
    # rendered from the exported dict, so report and results.json always agree
    report.write(export.to_dict(state["case"]), run.case_dir / "report.html", report.labels_from_spec(state["spec"], state["reviews"]))
    return {}, so.report()


NODES = [("ingest", ingest_node), ("policy", policy_node), ("doc_review", doc_review_node),
         ("extraction", extraction_node), ("form", form_node), ("rules", rules_node),
         ("export", export_node), ("report", report_node)]
