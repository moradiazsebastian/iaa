"""Guardar y leer corridas en la base de datos.

Una corrida se crea con estado `running` antes de empezar (así su traza se puede consultar
mientras avanza), y al terminar se completa con tópicos, asignaciones y métricas, o se marca
como `failed` con el error.
"""

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import (
    Engine,
    String,
    case,
    delete,
    func,
    insert,
    literal,
    select,
    union_all,
    update,
)
from sqlalchemy.orm import Session

from foco_social.db.models import (
    AnalysisWorkerRow,
    AssignmentRow,
    MonitoringSessionRow,
    Run,
    SpanRow,
    TopicRow,
)
from foco_social.runner import AnalysisResult

WORKER_TTL = timedelta(seconds=45)
ACTIVE_RUN_STATUSES = ("queued", "running")


class RunStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    # --- Escritura ----------------------------------------------------------------

    def create_run(
        self,
        run_id: str,
        theme: str,
        method: str,
        llm_model: str | None,
        params: dict[str, Any],
        user_id: str | None = None,
        user_email: str | None = None,
        *,
        queued: bool = False,
    ) -> None:
        with Session(self.engine) as session, session.begin():
            session.add(
                Run(
                    id=run_id,
                    user_id=user_id,
                    user_email=user_email,
                    status="queued" if queued else "running",
                    theme=theme,
                    method=method,
                    llm_model=llm_model,
                    params=_jsonable(params),
                    keywords=[],
                    stats={},
                    created_at=_now(),
                )
            )

    def finish_run(
        self,
        run_id: str,
        result: AnalysisResult,
        metrics: dict[str, Any] | None,
        *,
        worker_id: str | None = None,
    ) -> bool:
        frame = result.assignments_frame()
        with Session(self.engine) as session, session.begin():
            saved = session.execute(
                update(Run)
                .where(*_active_run(run_id, worker_id))
                .values(
                    status=result.stats.get("status", "succeeded"),
                    keywords=result.keywords,
                    keyword_plan=(
                        result.keyword_plan.model_dump() if result.keyword_plan else None
                    ),
                    stats=result.stats,
                    metrics=metrics,
                    finished_at=_now(),
                )
            )
            if saved.rowcount != 1:
                return False
            if result.topics:
                session.execute(
                    insert(TopicRow),
                    [{"run_id": run_id, **t.model_dump()} for t in result.topics],
                )
            if len(frame):
                session.execute(
                    insert(AssignmentRow),
                    [
                        {"run_id": run_id, "tweet_id": r.id, "topic_path": r.topic_path,
                         "text": r.text}
                        for r in frame.itertuples(index=False)
                    ],
                )  # fmt: skip
            return True

    def fail_run(self, run_id: str, error: str, *, worker_id: str | None = None) -> None:
        with Session(self.engine) as session, session.begin():
            session.execute(
                update(Run)
                .where(*_active_run(run_id, worker_id))
                .values(status="failed", error=error[:2000], finished_at=_now())
            )

    def heartbeat(self, worker_id: str, methods: list[str]) -> None:
        with Session(self.engine) as session, session.begin():
            session.merge(AnalysisWorkerRow(id=worker_id, seen_at=_now(), methods=methods))

    def worker_methods(self) -> set[str]:
        with Session(self.engine) as session:
            methods = session.scalars(
                select(AnalysisWorkerRow.methods).where(
                    AnalysisWorkerRow.seen_at >= _now() - WORKER_TTL
                )
            )
            return {method for group in methods for method in group}

    def retire_worker(self, worker_id: str) -> None:
        with Session(self.engine) as session, session.begin():
            session.execute(delete(AnalysisWorkerRow).where(AnalysisWorkerRow.id == worker_id))

    def expire_worker_runs(self, run_id: str | None = None) -> None:
        deadline = _now() - WORKER_TTL
        fresh_workers = select(AnalysisWorkerRow.id).where(AnalysisWorkerRow.seen_at >= deadline)
        owner = Run.stats["_worker"].as_string()
        stale = update(Run).where(
            Run.status == "running", owner.is_not(None), owner.not_in(fresh_workers)
        )
        if run_id is not None:
            stale = stale.where(Run.id == run_id)
        with Session(self.engine) as session, session.begin():
            session.execute(
                stale.values(
                    status="failed",
                    error="El worker se desconectó durante la ejecución.",
                    finished_at=_now(),
                )
            )
            if run_id is None:
                session.execute(
                    delete(AnalysisWorkerRow).where(AnalysisWorkerRow.seen_at < deadline)
                )

    def claim_run(self, worker_id: str, methods: list[str]) -> dict[str, Any] | None:
        with Session(self.engine) as session, session.begin():
            candidate = (
                session.execute(
                    select(Run.id, Run.params, Run.llm_model)
                    .where(Run.status == "queued", Run.method.in_(methods))
                    .order_by(Run.created_at, Run.id)
                    .limit(1)
                )
                .mappings()
                .first()
            )
            if candidate is None:
                return None
            claimed = session.execute(
                update(Run)
                .where(Run.id == candidate["id"], Run.status == "queued")
                .values(status="running", stats={"_worker": worker_id})
            )
            return dict(candidate) if claimed.rowcount == 1 else None

    def worker_owns_run(self, run_id: str, worker_id: str) -> bool:
        with Session(self.engine) as session:
            return session.scalar(select(Run.id).where(*_active_run(run_id, worker_id))) is not None

    def cancel_run(self, run_id: str) -> bool:
        with Session(self.engine) as session, session.begin():
            cancelled = session.execute(
                update(Run)
                .where(
                    Run.id == run_id,
                    Run.status.in_(ACTIVE_RUN_STATUSES),
                    Run.params["background"].as_boolean().is_(True),
                )
                .values(status="cancelled", finished_at=_now())
            )
            return cancelled.rowcount == 1

    def add_span(self, span: dict[str, Any]) -> None:
        row = {
            **span,
            "started_at": datetime.fromisoformat(span["started_at"]),
            "ended_at": datetime.fromisoformat(span["ended_at"]),
        }
        with Session(self.engine) as session, session.begin():
            session.execute(insert(SpanRow), [row])

    def delete_run(self, run_id: str) -> bool:
        with Session(self.engine) as session, session.begin():
            return session.execute(delete(Run).where(Run.id == run_id)).rowcount > 0

    # --- Lectura ------------------------------------------------------------------

    def exists(self, run_id: str) -> bool:
        with Session(self.engine) as session:
            return session.get(Run, run_id) is not None

    def list_runs(
        self, user_id: str | None = None, limit: int = 20, offset: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        """Corridas más recientes primero, con el total para paginar."""
        query = select(Run)
        count = select(func.count()).select_from(Run)
        if user_id is not None:
            query, count = query.where(Run.user_id == user_id), count.where(Run.user_id == user_id)
        with Session(self.engine) as session:
            total = session.scalar(count) or 0
            runs = session.scalars(
                query.order_by(Run.created_at.desc()).limit(limit).offset(offset)
            ).all()
            return [_run_summary(r) for r in runs], total

    def list_history(
        self,
        *,
        user_id: str | None,
        user_email: str | None,
        mine: bool,
        limit: int,
        offset: int,
    ) -> tuple[list[dict[str, Any]], int]:
        quick = select(
            literal("quick").label("kind"),
            Run.id,
            Run.created_at,
            Run.theme,
            Run.status,
            Run.user_email,
            Run.method,
            Run.llm_model.label("llm"),
            Run.stats["n_tweets"].as_integer().label("n_tweets"),
            Run.stats["cost_usd"].as_float().label("cost_usd"),
        )
        if mine and user_id is not None:
            quick = quick.where(Run.user_id == user_id)

        state = MonitoringSessionRow.state
        session = select(
            literal("session"),
            MonitoringSessionRow.id,
            MonitoringSessionRow.created_at,
            func.coalesce(
                state["proposal"]["scope"]["theme"].as_string(),
                func.substr(state["messages"][0]["content"].as_string(), 1, 200),
                func.substr(state["opening_turns"][0]["request"]["content"].as_string(), 1, 200),
                "Sesión sin iniciar",
            ),
            state["status"].as_string(),
            literal(user_email, type_=String()),
            literal(None, type_=String()),
            literal(None, type_=String()),
            state["result"]["stats"]["n_tweets"].as_integer(),
            case(
                (
                    state["result"]["trace"]["cost_complete"].as_boolean(),
                    state["result"]["trace"]["cost_usd"].as_float(),
                )
            ),
        ).where(MonitoringSessionRow.owner_id == user_id)

        entries = union_all(quick, session).subquery()
        page = (
            select(entries)
            .order_by(entries.c.created_at.desc(), entries.c.kind, entries.c.id)
            .limit(limit)
            .offset(offset)
        )
        with Session(self.engine) as db:
            total = db.scalar(select(func.count()).select_from(entries)) or 0
            items = [
                {**item, "created_at": _iso(item["created_at"])}
                for item in db.execute(page).mappings()
            ]
        return items, total

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        """La corrida completa: datos, tópicos y asignaciones (con el nombre de su tópico)."""
        with Session(self.engine) as session:
            run = session.get(Run, run_id)
            if run is None:
                return None
            topics = session.scalars(select(TopicRow).where(TopicRow.run_id == run_id)).all()
            rows = session.scalars(
                select(AssignmentRow).where(AssignmentRow.run_id == run_id)
            ).all()
            names = {t.path: t.name for t in topics}
            topic_list = sorted(
                (_topic_dict(t) for t in topics), key=lambda t: _path_key(t["path"])
            )
            return {
                **_run_summary(run),
                "params": run.params,
                "keyword_plan": run.keyword_plan,
                "stats": {key: value for key, value in run.stats.items() if key != "_worker"},
                "metrics": run.metrics,
                "error": run.error,
                "topics": topic_list,
                "assignments": [
                    {
                        "id": a.tweet_id,
                        "topic_path": a.topic_path,
                        "topic": names.get(a.topic_path.split(".")[0], "(sin tópico)"),
                        "subtopic": names.get(a.topic_path, "") if "." in a.topic_path else "",
                        "text": a.text,
                    }
                    for a in rows
                ],
            }

    def get_spans(self, run_id: str) -> list[dict[str, Any]] | None:
        """Los spans de la corrida en el formato del tracer, o None si la corrida no existe."""
        with Session(self.engine) as session:
            if session.get(Run, run_id) is None:
                return None
            spans = session.scalars(
                select(SpanRow).where(SpanRow.run_id == run_id).order_by(SpanRow.started_at)
            ).all()
            return [_span_dict(s) for s in spans]


# --- Auxiliares -------------------------------------------------------------------


def _active_run(run_id: str, worker_id: str | None):
    owner = Run.stats["_worker"].as_string()
    return (
        Run.id == run_id,
        Run.status == "running",
        owner == worker_id if worker_id else owner.is_(None),
    )


def _run_summary(run: Run) -> dict[str, Any]:
    return {
        "id": run.id,
        "user_id": run.user_id,
        "user_email": run.user_email,
        "status": run.status,
        "theme": run.theme,
        "method": run.method,
        "llm": run.llm_model,
        "keywords": run.keywords,
        "created_at": run.created_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "n_tweets": (run.stats or {}).get("n_tweets"),
        "cost_usd": (run.stats or {}).get("cost_usd"),
        "background": bool(run.params.get("background", False)),
    }


def _topic_dict(t: TopicRow) -> dict[str, Any]:
    return {
        "path": t.path,
        "name": t.name,
        "description": t.description,
        "level": t.level,
        "n_tweets": t.n_tweets,
        "share_of_parent": t.share_of_parent,
        "share_of_total": t.share_of_total,
        "sample_tweet_ids": t.sample_tweet_ids,
    }


def _span_dict(s: SpanRow) -> dict[str, Any]:
    return {
        "id": s.id,
        "parent_id": s.parent_id,
        "run_id": s.run_id,
        "name": s.name,
        "kind": s.kind,
        "started_at": _iso(s.started_at),
        "ended_at": _iso(s.ended_at),
        "duration_ms": s.duration_ms,
        "status": s.status,
        "error": s.error,
        "input": s.input,
        "output": s.output,
        "tokens_in": s.tokens_in,
        "tokens_out": s.tokens_out,
        "cost_usd": s.cost_usd,
        "cache_hit": s.cache_hit,
        "attributes": s.attributes,
    }


def _iso(value: datetime) -> str:
    # SQLite devuelve fechas sin zona; se guardaron en UTC
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat(timespec="microseconds")


def _path_key(path: str) -> list[int]:
    return [int(p) for p in path.split(".")]


def _jsonable(params: dict[str, Any]) -> dict[str, Any]:
    return {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in params.items()}


def _now() -> datetime:
    return datetime.now(timezone.utc)
