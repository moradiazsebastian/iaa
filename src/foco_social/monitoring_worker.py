"""Agrupación BERTopic sobre el corpus guardado de una ronda aprobada."""

from datetime import datetime, timezone

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from foco_social.config import Settings
from foco_social.db.models import MonitoringSessionRow
from foco_social.monitoring import (
    MONITORING_BERTOPIC,
    GroupingFit,
    MonitoringSession,
    PilotResult,
    SessionConflict,
    SessionStore,
    _public_spans,
)
from foco_social.monitoring_actions import AnalysisExecution
from foco_social.monitoring_explorer import EXPLORER_CAPABILITY, explore_topics
from foco_social.observability import MemorySink, Tracer, use_tracer
from foco_social.topic_models import fit_topics
from foco_social.trace_view import summarize_trace


def claim_monitoring_job(engine: Engine, worker_id: str, methods: list[str]) -> dict | None:
    steps = []
    if MONITORING_BERTOPIC in methods:
        steps.append("queued_grouping")
    if EXPLORER_CAPABILITY in methods:
        steps.append("queued_explorer")
    if not steps:
        return None
    data = MonitoringSessionRow.state
    with Session(engine) as db:
        candidates = db.execute(
            select(MonitoringSessionRow.id, MonitoringSessionRow.owner_id)
            .where(data["execution_step"].as_string().in_(steps))
            .order_by(MonitoringSessionRow.created_at)
            .limit(8)
        ).all()
    for session_id, owner_id in candidates:
        store = SessionStore(engine, owner_id)
        state, revision = store.load(session_id)
        if (
            not state.worker_job
            or state.worker_job.claimed_by
            or state.status != "running"
            or state.execution_step not in steps
        ):
            continue
        try:
            if expire_monitoring_job(store, state, revision):
                continue
            state.worker_job.claimed_by = worker_id
            state.execution_step = (
                "exploring_topics" if state.execution_step == "queued_explorer" else "grouping"
            )
            store.save(state, revision)
        except SessionConflict:
            continue
        return {"id": session_id, "owner_id": owner_id}
    return None


def execute_monitoring_job(
    store: SessionStore, state: MonitoringSession, revision: int, settings: Settings
) -> None:
    proposal, job = state.proposal, state.worker_job
    if (
        job
        and job.explorer_sample
        and state.pending_analysis
        and state.pending_analysis.scope.kind == "explore_topics"
        and state.execution_step == "exploring_topics"
    ):
        sink = MemorySink()
        tracer = Tracer(state.pending_analysis.id, sink)
        with use_tracer(tracer), tracer.span("fit.bertopic_explorer", "clustering"):
            job.explorer_topics = explore_topics(list(job.explorer_sample.values()))
        job.explorer_trace = _public_spans(sink.spans)
        job.claimed_by = None
        state.execution_step = "grouped"
        store.save(state, revision)
        return
    if (
        not proposal
        or not job
        or not job.corpus
        or job.fit is not None
        or proposal.topic_backend != "bertopic_worker"
        or state.execution_step != "grouping"
    ):
        raise SessionConflict("La agrupación encolada cambió.")
    settings = settings.model_copy(
        update={
            "topic_model": "bertopic",
            "embedding_model": job.embedding_model,
            "seed": job.seed,
        }
    )
    run_id = state.pending_analysis.id if state.pending_analysis else proposal.id
    sink = MemorySink()
    texts = [tweet.text for tweet in job.corpus.tweets]
    tracer = Tracer(run_id, sink)
    with use_tracer(tracer), tracer.span("fit.bertopic", "clustering") as span:
        fit = fit_topics(texts, None, settings)
        span.set_output(n_clusters=len(set(fit.labels.tolist())), n_texts=len(texts))
    job.fit = GroupingFit(
        labels=fit.labels.tolist(),
        confidence=fit.confidence.tolist(),
        sublabels=None if fit.sublabels is None else fit.sublabels.tolist(),
    )
    job.corpus.trace_spans.extend(_public_spans(sink.spans))
    job.claimed_by = None
    state.execution_step = "grouped"
    store.save(state, revision)


def expire_monitoring_job(store: SessionStore, state: MonitoringSession, revision: int) -> bool:
    if (
        not state.worker_job
        or state.execution_step == "grouped"
        or state.worker_job.deadline > datetime.now(timezone.utc)
    ):
        return False
    fail_monitoring_job(store, state, revision, "Venció el tiempo de espera de BERTopic.")
    return True


def fail_monitoring_job(
    store: SessionStore, state: MonitoringSession, revision: int, reason: str
) -> None:
    corpus = state.worker_job.corpus if state.worker_job else None
    trace = summarize_trace(corpus.trace_spans) if corpus else None
    if trace:
        trace.pop("errors", None)
    if plan := state.pending_analysis:
        state.analysis_executions.append(
            AnalysisExecution(
                proposal=plan,
                status="failed",
                reason=reason,
                created_at=state.decisions[-1].resolved_at,
                trace=trace,
                trace_spans=corpus.trace_spans if corpus else [],
            )
        )
        state.pending_analysis = None
        state.status = "completed"
    else:
        state.status = "failed"
        state.error = reason
        if corpus and corpus.live_coverage and trace:
            trace["status"] = "analysis_error"
            state.result = PilotResult(
                topics=[],
                assignments=[],
                stats={"n_tweets": len(corpus.tweets), "status": "analysis_error"},
                trace=trace,
                trace_spans=corpus.trace_spans,
                tweet_reviews=corpus.reviews,
                coverage=corpus.coverage,
                live_coverage=corpus.live_coverage,
            )
        elif trace:
            state.orchestration_traces.append({"kind": "failed_search", **trace})
    state.worker_job = None
    state.execution_step = None
    store.save(state, revision)
