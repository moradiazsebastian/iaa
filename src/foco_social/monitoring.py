"""Sesiones durables para planificar, aprobar y ejecutar una búsqueda piloto."""

import logging
from datetime import datetime, timezone
from hashlib import sha256
from math import ceil
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from foco_social.analysis_tools import NoTweetsFound
from foco_social.config import Settings
from foco_social.db.models import MonitoringSessionRow
from foco_social.decisions import DECISION_MODELS, decision_key
from foco_social.llm import (
    LLM,
    LLMConfigurationError,
    resolve_route,
    validate_analysis_llm,
    validate_llm_task,
)
from foco_social.observability import MemorySink, Tracer, use_tracer
from foco_social.runner import run_analysis
from foco_social.schemas import Topic
from foco_social.sources import StaticSource
from foco_social.trace_view import summarize_trace
from foco_social.tweet_analysis import (
    BATCH_SIZE,
    MAX_CLASSIFIED,
    Classifier,
    Coverage,
    ReviewedSource,
    TweetReview,
)

log = logging.getLogger(__name__)
MAX_PILOT_TWEETS = 300
Keyword = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Keywords = Annotated[list[Keyword], Field(min_length=1, max_length=20)]
Status = Literal[
    "draft", "planning", "awaiting_approval", "running", "completed", "rejected", "failed"
]

PLAN_PROMPT = (
    "Armá un plan de búsqueda sobre la situación del usuario para consultar un archivo de tweets. "
    "Devolvé un título corto, términos o frases alternativas que se buscarán con OR y el motivo "
    "de la búsqueda. Usá entre 1 y 20 términos concretos. Si hay fechas explícitas, devolvelas "
    "en ISO 8601 con zona horaria UTC. Si falta un extremo, usá null en ese campo. "
    "La aprobación de la búsqueda ocurre en otro paso."
)


class SessionCreate(BaseModel):
    use_llm: bool = True


class Situation(BaseModel):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=2000)]
    keywords: Keywords | None = None


class PilotScope(BaseModel):
    theme: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
    keywords: Keywords
    since: AwareDatetime | None = None
    until: AwareDatetime | None = None
    max_tweets: int = Field(100, ge=12, le=MAX_PILOT_TWEETS)
    classification: Classifier = "local"
    sentiment_target: Keyword | None = None

    @model_validator(mode="after")
    def ordered_dates(self):
        if self.since and self.until and self.since > self.until:
            raise ValueError("La fecha inicial debe ser anterior o igual a la final.")
        if self.sentiment_target and self.classification == "local":
            raise ValueError("Para estimar sentimiento seleccioná un clasificador con IA.")
        return self


class PilotIntent(BaseModel):
    theme: str
    keywords: list[str]
    since: str | None
    until: str | None
    reason: str


class Proposal(BaseModel):
    id: str
    scope: PilotScope
    reason: str
    dataset: str
    dataset_revision: str
    models: dict[str, str]
    max_cost_usd: float | None
    max_llm_calls: int
    classification_options: list[Classifier] = Field(default_factory=lambda: ["local"])


class Decision(BaseModel):
    proposal_id: str
    action: Literal["approve", "edit", "reject"]
    scope: PilotScope | None = None

    @model_validator(mode="after")
    def scope_only_for_edits(self):
        if (self.action == "edit") != (self.scope is not None):
            raise ValueError("Enviá scope solo al editar, con los valores completos.")
        return self


class RecordedDecision(BaseModel):
    decision: Decision
    resolved_at: datetime


class PilotResult(BaseModel):
    topics: list[Topic]
    assignments: list[dict[str, str]]
    stats: dict
    trace: dict
    tweet_reviews: list[TweetReview] = Field(default_factory=list)
    coverage: Coverage | None = None


class MonitoringSession(BaseModel):
    id: str
    created_at: datetime
    use_llm: bool
    status: Status = "draft"
    messages: list[Situation] = Field(default_factory=list)
    proposal: Proposal | None = None
    decisions: list[RecordedDecision] = Field(default_factory=list)
    result: PilotResult | None = None
    error: str | None = None


class SessionNotFound(Exception):
    pass


class SessionConflict(Exception):
    pass


class SessionStore:
    def __init__(self, engine: Engine, owner_id: str | None):
        self.engine = engine
        self.owner_id = owner_id

    def create(self, request: SessionCreate) -> MonitoringSession:
        state = MonitoringSession(
            id=uuid4().hex, created_at=datetime.now(timezone.utc), use_llm=request.use_llm
        )
        with Session(self.engine) as db, db.begin():
            db.add(
                MonitoringSessionRow(
                    id=state.id,
                    owner_id=self.owner_id,
                    created_at=state.created_at,
                    revision=0,
                    state=state.model_dump(mode="json"),
                )
            )
        return state

    def load(self, session_id: str) -> tuple[MonitoringSession, int]:
        with Session(self.engine) as db:
            row = db.scalar(
                select(MonitoringSessionRow).where(
                    MonitoringSessionRow.id == session_id,
                    MonitoringSessionRow.owner_id == self.owner_id,
                )
            )
            if row is None:
                raise SessionNotFound
            return MonitoringSession.model_validate(row.state), row.revision

    def save(self, state: MonitoringSession, revision: int) -> int:
        with Session(self.engine) as db, db.begin():
            result = db.execute(
                update(MonitoringSessionRow)
                .where(
                    MonitoringSessionRow.id == state.id,
                    MonitoringSessionRow.owner_id == self.owner_id,
                    MonitoringSessionRow.revision == revision,
                )
                .values(revision=revision + 1, state=state.model_dump(mode="json"))
            )
            if result.rowcount != 1:
                raise SessionConflict("La sesión cambió. Volvé a consultar su estado.")
        return revision + 1


class MonitoringService:
    def __init__(self, store: SessionStore, settings: Settings):
        self.store = store
        self.settings = settings

    def start_plan(self, session_id: str, message: Situation) -> MonitoringSession:
        state, revision = self.store.load(session_id)
        if state.status != "draft":
            raise SessionConflict("La sesión ya tiene una situación inicial.")
        state.messages.append(message)
        state.status = "planning"
        revision = self.store.save(state, revision)
        try:
            scope, reason = self._plan(state, message)
            state.proposal = self._proposal(state, scope, reason, select_classifier=True)
            state.status = "awaiting_approval"
        except Exception:
            log.exception("No se pudo preparar el piloto de %s", session_id)
            state.status = "failed"
            state.error = (
                "No se pudo armar el plan. Revisá la configuración de IA o indicá palabras clave."
            )
        self.store.save(state, revision)
        return state

    def decide(self, session_id: str, decision: Decision) -> MonitoringSession:
        state, revision = self.store.load(session_id)
        if any(record.decision == decision for record in state.decisions):
            return state
        proposal = state.proposal
        if (
            state.status != "awaiting_approval"
            or proposal is None
            or proposal.id != decision.proposal_id
        ):
            raise SessionConflict("La propuesta ya no está pendiente. Consultá la sesión actual.")

        state.decisions.append(
            RecordedDecision(decision=decision, resolved_at=datetime.now(timezone.utc))
        )
        if decision.scope is not None:
            state.proposal = self._proposal(
                state, decision.scope, "Alcance editado por el usuario."
            )
            self.store.save(state, revision)
            return state
        if decision.action == "reject":
            state.status = "rejected"
            self.store.save(state, revision)
            return state

        current = self._proposal(state, proposal.scope, proposal.reason)
        if (
            current.model_copy(
                update={
                    "id": proposal.id,
                    "classification_options": proposal.classification_options,
                }
            )
            != proposal
        ):
            raise SessionConflict("Cambió la configuración del piloto. Revisá y editá el plan.")
        state.status = "running"
        # Reclamar la propuesta antes de ejecutar evita repetir el piloto ante reintentos HTTP.
        try:
            revision = self.store.save(state, revision)
        except SessionConflict:
            latest, _ = self.store.load(session_id)
            if any(record.decision == decision for record in latest.decisions):
                return latest
            raise

        try:
            state.result = self._execute(state, proposal)
            state.status = "completed"
        except Exception:
            log.exception("No se pudo ejecutar el piloto de %s", state.id)
            state.status = "failed"
            state.error = (
                "No se pudo ejecutar la búsqueda piloto. Revisá el dataset y la configuración."
            )
        self.store.save(state, revision)
        return state

    def _run_settings(self, state: MonitoringSession) -> Settings:
        updates = {"topic_model": "kmeans"}
        if not state.use_llm:
            updates["llm_provider"] = "none"
        return self.settings.model_copy(update=updates)

    def _plan(self, state: MonitoringSession, message: Situation) -> tuple[PilotScope, str]:
        if message.keywords is not None or not state.use_llm:
            keywords = message.keywords or [message.content[:100]]
            return PilotScope(theme=message.content[:200], keywords=keywords), "Búsqueda inicial."
        settings = self._run_settings(state)
        tracer = Tracer(state.id, prices=settings.llm_prices, max_cost_usd=settings.max_cost_usd)
        with use_tracer(tracer):
            intent = LLM(settings).structured(
                PilotIntent, PLAN_PROMPT, message.content, task="orchestrate"
            )
        return PilotScope(
            theme=intent.theme,
            keywords=list(dict.fromkeys(intent.keywords)),
            since=intent.since,
            until=intent.until,
        ), intent.reason

    def _proposal(
        self,
        state: MonitoringSession,
        scope: PilotScope,
        reason: str,
        *,
        select_classifier: bool = False,
    ) -> Proposal:
        settings = self._run_settings(state)
        path = settings.data_path.resolve()
        try:
            info = path.stat()
        except OSError as exc:
            raise SessionConflict("El dataset del piloto no está disponible.") from exc
        revision = sha256(f"{path}|{info.st_size}|{info.st_mtime_ns}".encode()).hexdigest()
        models = {}
        classifier_models: dict[Classifier, str] = {}
        if state.use_llm:
            validate_analysis_llm(settings, scope.keywords)
            if settings.llm_provider == "none":
                raise SessionConflict("No hay IA configurada para la sesión.")
            for task in ("label_topics", "reassign"):
                route = resolve_route(settings, task)
                models[task] = f"{route.provider}:{route.model}"
            classifier_models = _classification_models(settings)
        classification_options: list[Classifier] = [*classifier_models, "local"]
        if select_classifier:
            scope = scope.model_copy(update={"classification": classification_options[0]})
        elif scope.classification not in classification_options:
            raise SessionConflict("El clasificador elegido no está disponible. Revisá el plan.")
        classification_calls = 0
        if scope.classification != "local":
            models["classify_tweets"] = classifier_models[scope.classification]
            classification_calls = ceil(min(scope.max_tweets, MAX_CLASSIFIED) / BATCH_SIZE)
        return Proposal(
            id=uuid4().hex,
            scope=scope,
            reason=reason,
            dataset=path.name,
            dataset_revision=revision,
            models=models,
            max_cost_usd=settings.max_cost_usd if state.use_llm else None,
            max_llm_calls=(
                1
                + ceil(min(scope.max_tweets, settings.max_llm_reassign) / 40)
                + classification_calls
                if models
                else 0
            ),
            classification_options=classification_options,
        )

    def _execute(self, state: MonitoringSession, proposal: Proposal) -> PilotResult:
        sink = MemorySink()
        scope = proposal.scope
        settings = self._run_settings(state)
        llm = LLM(settings)
        provider = (
            resolve_route(settings, "classify_tweets").provider
            if scope.classification != "local"
            else "none"
        )
        source = ReviewedSource(
            StaticSource(settings.data_path),
            llm,
            theme=scope.theme,
            situation=state.messages[0].content,
            mode=scope.classification,
            sentiment_target=scope.sentiment_target,
            provider=provider,
            key=decision_key(settings, provider) if scope.classification == "decisions" else None,
        )
        try:
            result = run_analysis(
                settings,
                theme=scope.theme,
                keywords=scope.keywords,
                since=scope.since,
                until=scope.until,
                n_topics=3,
                depth=1,
                max_tweets=scope.max_tweets,
                trace_sink=sink,
                run_id=proposal.id,
                llm=llm,
                source=source,
            )
        except NoTweetsFound:
            summary = summarize_trace(sink.spans)
            summary.pop("errors", None)
            status = "no_relevant" if source.reviews else "no_matches"
            summary["status"] = status
            return PilotResult(
                topics=[],
                assignments=[],
                stats={"n_tweets": 0, "status": status},
                trace=summary,
                tweet_reviews=source.reviews,
                coverage=source.coverage,
            )
        summary = summarize_trace(sink.spans)
        summary.pop("errors", None)
        return PilotResult(
            topics=result.topics,
            assignments=result.assignments_frame().to_dict("records"),
            stats=result.stats,
            trace=summary,
            tweet_reviews=source.reviews,
            coverage=source.coverage,
        )


def _classification_models(settings: Settings) -> dict[Classifier, str]:
    try:
        route = resolve_route(settings, "classify_tweets")
    except LLMConfigurationError:
        return {}

    models: dict[Classifier, str] = {}
    if route.provider in DECISION_MODELS and not route.base_url:
        try:
            decision_key(settings, route.provider)
        except LLMConfigurationError:
            pass
        else:
            models["decisions"] = f"{route.provider}:decisions/{DECISION_MODELS[route.provider]}"
    try:
        validate_llm_task(settings, "classify_tweets")
    except LLMConfigurationError:
        pass
    else:
        models["structured"] = f"{route.provider}:{route.model}"
    return models
