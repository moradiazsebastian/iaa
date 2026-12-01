"""Procesamiento de las búsquedas de monitoreo aprobadas y encoladas."""

from datetime import datetime, timezone

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from foco_social.config import Settings
from foco_social.db.models import MonitoringSessionRow
from foco_social.monitoring import (
    MONITORING_BERTOPIC,
    MONITORING_BERTOPIC_LIVE,
    MonitoringService,
    MonitoringSession,
    SessionConflict,
    SessionStore,
)
from foco_social.monitoring_actions import AnalysisExecution


def claim_monitoring_job(engine: Engine, worker_id: str, methods: list[str]) -> dict | None:
    if MONITORING_BERTOPIC not in methods:
        return None
    data = MonitoringSessionRow.state
    filters = [data["execution_step"].as_string() == "queued"]
    if MONITORING_BERTOPIC_LIVE not in methods:
        filters.append(data["proposal"]["scope"]["source"].as_string() == "dataset")
    with Session(engine) as db:
        candidates = db.execute(
            select(MonitoringSessionRow.id, MonitoringSessionRow.owner_id)
            .where(*filters)
            .order_by(MonitoringSessionRow.created_at)
            .limit(8)
        ).all()
    for session_id, owner_id in candidates:
        store = SessionStore(engine, owner_id)
        state, revision = store.load(session_id)
        if not state.worker_job or state.worker_job.claimed_by or state.status != "running":
            continue
        try:
            if expire_monitoring_job(store, state, revision):
                continue
            state.worker_job.claimed_by = worker_id
            state.execution_step = "reclassifying" if state.pending_analysis else "preparing_search"
            store.save(state, revision)
        except SessionConflict:
            continue
        return {"id": session_id, "owner_id": owner_id}
    return None


def execute_monitoring_job(
    store: SessionStore, state: MonitoringSession, revision: int, settings: Settings
) -> None:
    proposal, job = state.proposal, state.worker_job
    if not proposal or not job or proposal.topic_backend != "bertopic_worker":
        raise SessionConflict("La búsqueda encolada cambió.")
    monitor = MonitoringService(store, settings)
    current = monitor._proposal(
        state, proposal.scope, proposal.reason, topic_backend="bertopic_worker"
    )
    if (
        current.dataset_revision != proposal.dataset_revision
        or current.models != proposal.models
        or current.max_cost_usd != proposal.max_cost_usd
    ):
        raise SessionConflict(
            "La fuente, los modelos o el presupuesto del worker difieren del plan aprobado."
        )
    if plan := state.pending_analysis:
        if not state.result or plan.scope.kind != "reclassify":
            raise SessionConflict("La reclasificación encolada cambió.")
        current_plan = monitor._analysis_proposal(
            state.model_copy(update={"status": "completed"}), plan.scope
        )
        if current_plan.models != plan.models:
            raise SessionConflict("El clasificador del worker difiere del plan aprobado.")
        budgets = [
            value for value in (job.analysis_budget, current_plan.max_cost_usd) if value is not None
        ]
        monitor._finish_analysis(
            state,
            revision,
            proposal,
            state.result,
            plan,
            state.decisions[-1].resolved_at,
            min(budgets, default=None),
        )
    else:
        monitor._check_search_budget(state, proposal)
        monitor._finish_search(state, revision, proposal)


def expire_monitoring_job(store: SessionStore, state: MonitoringSession, revision: int) -> bool:
    if not state.worker_job or state.worker_job.deadline > datetime.now(timezone.utc):
        return False
    fail_monitoring_job(store, state, revision, "Venció el tiempo de espera de BERTopic.")
    return True


def fail_monitoring_job(
    store: SessionStore, state: MonitoringSession, revision: int, reason: str
) -> None:
    if plan := state.pending_analysis:
        state.analysis_executions.append(
            AnalysisExecution(
                proposal=plan,
                status="failed",
                reason=reason,
                created_at=state.decisions[-1].resolved_at,
            )
        )
        state.pending_analysis = None
        state.status = "completed"
    else:
        state.status = "failed"
        state.error = reason
    state.worker_job = None
    state.execution_step = None
    store.save(state, revision)
