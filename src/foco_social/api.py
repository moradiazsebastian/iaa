"""API HTTP del agente (FastAPI). La usa la app web; la CLI no la necesita.

Local:   uvicorn foco_social.api:app --reload --port 8000
Vercel:  se despliega a través de api/index.py
"""

import logging
import os
import tempfile
import uuid
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from foco_social import __version__
from foco_social.auth import User, current_user
from foco_social.config import Settings, available_models, get_settings
from foco_social.db import DatabaseSink, RunStore, get_engine
from foco_social.db.store import ACTIVE_RUN_STATUSES
from foco_social.evaluation.metrics import evaluate
from foco_social.llm import LLMConfigurationError, validate_analysis_llm
from foco_social.monitoring import (
    Decision,
    FollowupRequest,
    MonitoringService,
    MonitoringSession,
    SessionConflict,
    SessionCreate,
    SessionNotFound,
    SessionStore,
    Situation,
)
from foco_social.monitoring_actions import AnalysisRequest
from foco_social.monitoring_stream import stream_session
from foco_social.monitoring_worker import expire_monitoring_job
from foco_social.runner import run_analysis
from foco_social.schemas import KeywordPlan, Topic
from foco_social.sources import StaticSource
from foco_social.trace_view import summarize_trace

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]  # raíz del repositorio

# El usuario de la sesión (None si el login no está activo; ver auth.py)
CurrentUser = Annotated[User | None, Depends(current_user)]

app = FastAPI(title="Foco Social API", version=__version__)
app.add_middleware(
    CORSMiddleware,
    # Solo para desarrollo local: en Vercel la web y la API comparten dominio
    allow_origins=os.environ.get("CORS_ORIGINS", "http://localhost:3000").split(","),
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["*"],
)


# --- Contrato -------------------------------------------------------------------


class RunRequest(BaseModel):
    theme: str = Field(min_length=2, max_length=200, examples=["elecciones presidenciales"])
    keywords: list[str] | None = Field(
        None, description="Si se omite, las propone el LLM a partir de la temática"
    )
    method: Literal["kmeans", "lda", "bertopic"] = "kmeans"
    n_topics: int | None = Field(None, ge=2, le=15, description="None = automático")
    n_subtopics: int | None = Field(None, ge=2, le=10, description="None = automático")
    depth: int = Field(2, ge=1, le=3, description="1 = tópicos, 2 = + subtópicos")
    max_tweets: int = Field(2000, ge=10, le=5000)
    since: datetime | None = None
    until: datetime | None = None
    use_llm: bool = True
    model: str | None = Field(
        None, description="Uno de `llm_models` de /api/options; None = el modelo por defecto"
    )
    evaluate: bool = Field(True, description="Comparar contra etiquetas manuales, si hay")
    background: bool = False
    run_id: str | None = Field(
        None,
        pattern=r"^[A-Za-z0-9_-]{8,64}$",
        description="Id generado por la web para consultar la traza mientras la corrida avanza",
    )


class TweetAssignment(BaseModel):
    id: str
    topic_path: str
    topic: str
    subtopic: str
    text: str


class RunResponse(BaseModel):
    run_id: str
    theme: str
    method: str
    llm: str | None = Field(description="Modelo usado, o None si se corrió sin LLM")
    keywords: list[str]
    keyword_plan: KeywordPlan | None = Field(
        None, description="De dónde salieron las keywords y cuántos mensajes trajo cada una"
    )
    stats: dict = Field(description="seconds, n_tweets, llm_calls, llm_cache_hits")
    topics: list[Topic]
    assignments: list[TweetAssignment]
    metrics: dict | None = Field(description="ARI / NMI / matched_accuracy, si hay etiquetas")


class QueuedRun(BaseModel):
    run_id: str
    status: str


class ModelOption(BaseModel):
    id: str
    label: str


class Options(BaseModel):
    methods: list[str]
    llm_available: bool
    llm_provider: str
    llm_model: str = Field(description="Modelo por defecto")
    llm_models: list[ModelOption] = Field(description="Modelos que se pueden elegir")
    dataset: str
    dataset_has_labels: bool
    history_available: bool = Field(description="Hay base de datos: se guarda el historial")
    auth_required: bool = Field(description="La API pide login (Supabase con Google)")
    live_search_available: bool = False
    background_methods: list[str] = Field(default_factory=list)


class RunSummary(BaseModel):
    id: str
    user_email: str | None = Field(description="Quién la ejecutó (None sin login)")
    status: str = Field(description="running, succeeded, degraded o failed")
    theme: str
    method: str
    llm: str | None
    keywords: list[str]
    created_at: str
    finished_at: str | None
    n_tweets: int | None
    cost_usd: float | None
    background: bool = False


class RunList(BaseModel):
    runs: list[RunSummary]
    total: int


class HistoryEntry(BaseModel):
    kind: Literal["quick", "session"]
    id: str
    theme: str
    status: str
    user_email: str | None
    created_at: str
    n_tweets: int | None
    cost_usd: float | None
    method: str | None
    llm: str | None


class HistoryPage(BaseModel):
    entries: list[HistoryEntry]
    total: int


class RunDetail(RunSummary):
    params: dict
    keyword_plan: KeywordPlan | None = Field(
        None, description="None en corridas anteriores a la migración 0004"
    )
    stats: dict
    metrics: dict | None
    error: str | None
    topics: list[Topic]
    assignments: list[TweetAssignment]


class Trace(BaseModel):
    summary: dict = Field(description="Totales: estado, duración, tokens, costo, eventos, errores")
    spans: list[dict]


# --- Endpoints ------------------------------------------------------------------


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": __version__}


@app.get("/api/options", response_model=Options)
def options() -> Options:
    """Qué puede elegir la interfaz: métodos instalados y si hay un LLM configurado."""
    settings = _settings()
    store = _store(settings)
    background = store.worker_methods() if settings.analysis_worker_enabled and store else set()
    bertopic = (
        "bertopic" in background if settings.analysis_worker_enabled else find_spec("bertopic")
    )
    methods = ["kmeans", "lda"] + (["bertopic"] if bertopic else [])
    return Options(
        methods=methods,
        llm_available=_llm_available(settings),
        llm_provider=settings.llm_provider,
        llm_model=settings.llm_model,
        llm_models=[ModelOption(id=k, label=v) for k, v in available_models(settings).items()],
        dataset=settings.data_path.name,
        dataset_has_labels=(
            settings.data_path.is_file() and StaticSource(settings.data_path).labels() is not None
        ),
        history_available=store is not None,
        auth_required=settings.auth_enabled,
        live_search_available=bool(settings.twitterapi_io_api_key),
        background_methods=sorted(background & {"kmeans", "lda", "bertopic"}),
    )


@app.get("/api/me")
def me(user: CurrentUser) -> dict:
    """El usuario de la sesión. Sirve para que la web confirme que la cuenta está habilitada."""
    return {"id": user.id, "email": user.email} if user else {"id": None, "email": None}


@app.post(
    "/api/runs", response_model=RunResponse | QueuedRun, responses={202: {"model": QueuedRun}}
)
def create_run(req: RunRequest, user: CurrentUser, response: Response) -> RunResponse | QueuedRun:
    """Ejecuta el agente y devuelve tópicos, asignaciones y métricas.

    Con base de datos, la corrida se guarda con estado `running` antes de empezar y cada
    paso se escribe al terminar: `GET /api/runs/{run_id}/trace` muestra el avance.
    """
    settings = _settings(method=req.method, use_llm=req.use_llm)
    if req.use_llm:
        if settings.llm_provider == "none":
            raise HTTPException(503, "No hay un LLM configurado. Reintentá con use_llm=false.")
        if req.model:
            if req.model not in available_models(settings):
                raise HTTPException(400, f"Modelo no disponible: {req.model}")
            settings = settings.model_copy(update={"llm_model": req.model})
        try:
            validate_analysis_llm(settings, req.keywords)
        except LLMConfigurationError as e:
            raise HTTPException(503, str(e)) from e

    run_id = req.run_id or uuid.uuid4().hex
    store = _store(settings)
    if req.background or (req.method == "bertopic" and settings.analysis_worker_enabled):
        if not settings.analysis_worker_enabled or store is None:
            raise HTTPException(503, "La cola de análisis no está configurada.")
        response.status_code = 202
        return _enqueue_run(store, req, settings, run_id, user)
    sink = None
    if store is not None:
        llm_model = settings.llm_model if settings.llm_provider != "none" else None
        try:
            if store.exists(run_id):
                raise HTTPException(409, f"Ya existe una corrida con id {run_id}")
            store.create_run(
                run_id,
                req.theme,
                req.method,
                llm_model,
                req.model_dump(exclude={"run_id", "background"}),
                user_id=user.id if user else None,
                user_email=user.email if user else None,
            )
            sink = DatabaseSink(store)
        except HTTPException:
            raise
        except Exception:
            # Base caída o sin migrar: el análisis corre igual, sin historial
            log.exception("No se pudo registrar la corrida %s en la base", run_id)
            store = None

    return _execute_run(req, settings, run_id, store, sink)


def _enqueue_run(
    store: RunStore, req: RunRequest, settings: Settings, run_id: str, user: User | None
) -> QueuedRun:
    owner = user.id if user else None
    request = req.model_dump(mode="json", exclude={"run_id"})
    request.update(background=True, _provider=settings.llm_provider)

    def existing():
        saved = store.get_run(run_id)
        if saved and saved["user_id"] == owner and saved["params"] == request:
            return QueuedRun(run_id=run_id, status=saved["status"])
        if saved:
            raise HTTPException(409, f"Ya existe una corrida con id {run_id}")
        return None

    if saved := existing():
        return saved
    if req.method not in store.worker_methods():
        raise HTTPException(503, "No hay un worker disponible para este método.")
    try:
        store.create_run(
            run_id,
            req.theme,
            req.method,
            settings.llm_model if req.use_llm else None,
            request,
            user_id=owner,
            user_email=user.email if user else None,
            queued=True,
        )
    except IntegrityError:
        if saved := existing():
            return saved
        raise
    return QueuedRun(run_id=run_id, status="queued")


def _execute_run(
    req: RunRequest,
    settings: Settings,
    run_id: str,
    store: RunStore | None,
    sink: DatabaseSink | None,
    *,
    worker_id: str | None = None,
) -> RunResponse:
    try:
        result = run_analysis(
            settings,
            theme=req.theme,
            keywords=req.keywords,
            n_topics=req.n_topics,
            n_subtopics=req.n_subtopics,
            depth=req.depth,
            max_tweets=req.max_tweets,
            since=req.since,
            until=req.until,
            run_id=run_id,
            trace_sink=sink,
        )
    except ValueError as e:  # no se encontraron mensajes, o respuesta inválida del LLM
        _fail(store, run_id, e, worker_id=worker_id)
        raise HTTPException(404 if "No se encontraron" in str(e) else 502, str(e)) from e
    except ImportError as e:  # método no instalado (p. ej. BERTopic)
        _fail(store, run_id, e, worker_id=worker_id)
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        _fail(store, run_id, e, worker_id=worker_id)
        raise

    frame = result.assignments_frame()
    metrics = None
    gold = StaticSource(settings.data_path).labels() if req.evaluate else None
    if gold is not None:
        metrics = evaluate(
            frame.set_index("id")["topic_path"], gold, req.depth, result.topic_names()
        )
    if store is not None:
        try:
            store.finish_run(run_id, result, metrics, worker_id=worker_id)
        except Exception as e:
            # El análisis terminó: se devuelve igual aunque no se haya podido guardar
            log.exception("No se pudo guardar la corrida %s", run_id)
            _fail(
                store,
                run_id,
                RuntimeError(f"No se pudo guardar el resultado: {e}"),
                worker_id=worker_id,
            )

    return RunResponse(
        run_id=run_id,
        theme=req.theme,
        method=req.method,
        llm=settings.llm_model if settings.llm_provider != "none" else None,
        keywords=result.keywords,
        keyword_plan=result.keyword_plan,
        stats=result.stats,
        topics=result.topics,
        assignments=frame.to_dict("records"),
        metrics=metrics,
    )


@app.get("/api/runs", response_model=RunList)
def list_runs(
    user: CurrentUser,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    mine: bool = Query(False, description="Solo las corridas del usuario de la sesión"),
) -> RunList:
    """Historial del equipo, la corrida más reciente primero."""
    user_id = user.id if (mine and user) else None
    runs, total = _require_store().list_runs(user_id=user_id, limit=limit, offset=offset)
    return RunList(runs=runs, total=total)


@app.get("/api/history")
def list_history(
    user: CurrentUser,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    mine: bool = False,
) -> HistoryPage:
    entries, total = _require_store().list_history(
        user_id=user.id if user else None,
        user_email=user.email if user else None,
        mine=mine,
        limit=limit,
        offset=offset,
    )
    return HistoryPage(entries=entries, total=total)


@app.get("/api/runs/{run_id}", response_model=RunDetail)
def get_run(run_id: str, user: CurrentUser) -> RunDetail:
    store = _require_store()
    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(404, "No existe esa corrida")
    if run["background"] and run["status"] == "running":
        store.expire_worker_runs(run_id)
        run = store.get_run(run_id)
        if run is None:
            raise HTTPException(404, "No existe esa corrida")
    return RunDetail(**run)


@app.get("/api/runs/{run_id}/trace", response_model=Trace)
def get_trace(run_id: str, user: CurrentUser) -> Trace:
    """Ejecución paso a paso. Mientras la corrida está en curso, trae los pasos terminados."""
    spans = _require_store().get_spans(run_id)
    if spans is None:
        raise HTTPException(404, "No existe esa corrida")
    return Trace(summary=summarize_trace(spans), spans=spans)


@app.delete("/api/runs/{run_id}", status_code=204)
def delete_run(run_id: str, user: CurrentUser) -> None:
    """Borra una corrida con su traza. Solo la puede borrar quien la ejecutó."""
    store = _require_store()
    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(404, "No existe esa corrida")
    if run["user_id"] and (user is None or run["user_id"] != user.id):
        raise HTTPException(403, "Solo quien ejecutó la corrida puede borrarla")
    if run["background"] and run["status"] in ACTIVE_RUN_STATUSES:
        raise HTTPException(409, "Cancelá la corrida antes de borrarla.")
    store.delete_run(run_id)


@app.post("/api/runs/{run_id}/cancel", response_model=QueuedRun)
def cancel_run(run_id: str, user: CurrentUser) -> QueuedRun:
    store = _require_store()
    run = store.get_run(run_id)
    if run is None:
        raise HTTPException(404, "No existe esa corrida")
    if run["user_id"] and (user is None or run["user_id"] != user.id):
        raise HTTPException(403, "Solo quien ejecutó la corrida puede cancelarla")
    if run["status"] == "cancelled" or store.cancel_run(run_id):
        return QueuedRun(run_id=run_id, status="cancelled")
    latest = store.get_run(run_id)
    if latest and latest["status"] == "cancelled":
        return QueuedRun(run_id=run_id, status="cancelled")
    raise HTTPException(409, "La corrida ya no se puede cancelar.")


# --- Sesiones de monitoreo ------------------------------------------------------


def _monitoring(user: CurrentUser) -> MonitoringService:
    settings = _settings()
    if not settings.database_url:
        raise HTTPException(503, "El monitoreo requiere una base de datos configurada.")
    store = SessionStore(get_engine(settings.database_url), user.id if user else None)
    return MonitoringService(store, settings)


Monitor = Annotated[MonitoringService, Depends(_monitoring)]


@app.post("/api/sessions", status_code=201)
def create_session(req: SessionCreate, monitor: Monitor) -> MonitoringSession:
    source = req.source
    if source == "auto":
        source = "twitterapi" if monitor.settings.twitterapi_io_api_key else "dataset"
    caps = [
        limit
        for limit in (req.max_cost_usd, monitor.settings.monitoring_max_cost_usd)
        if limit is not None
    ]
    return monitor.store.create(
        req.model_copy(update={"source": source, "max_cost_usd": min(caps, default=None)})
    )


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str, monitor: Monitor) -> MonitoringSession:
    state, revision = monitor.store.load(session_id)
    try:
        expire_monitoring_job(monitor.store, state, revision)
    except SessionConflict:
        state, _ = monitor.store.load(session_id)
    return state


@app.post("/api/sessions/{session_id}/resume-grouping", response_model=MonitoringSession)
def resume_grouping(session_id: str, monitor: Monitor) -> MonitoringSession:
    return monitor.resume_grouping(session_id)


@app.post("/api/sessions/{session_id}/messages", response_model=MonitoringSession)
def send_situation(
    session_id: str, req: Situation, monitor: Monitor, request: Request
) -> MonitoringSession | StreamingResponse:
    if "text/event-stream" in request.headers.get("accept", ""):
        return stream_session(lambda: monitor.start_plan(session_id, req))
    return monitor.start_plan(session_id, req)


@app.post("/api/sessions/{session_id}/decisions", response_model=MonitoringSession)
def resolve_proposal(
    session_id: str, req: Decision, monitor: Monitor, request: Request
) -> MonitoringSession | StreamingResponse:
    if "text/event-stream" in request.headers.get("accept", ""):
        return stream_session(lambda: monitor.decide(session_id, req))
    try:
        return monitor.decide(session_id, req)
    except LLMConfigurationError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.post("/api/sessions/{session_id}/turns", response_model=MonitoringSession)
def send_followup(
    session_id: str, req: FollowupRequest, monitor: Monitor, request: Request
) -> MonitoringSession | StreamingResponse:
    if "text/event-stream" in request.headers.get("accept", ""):
        return stream_session(lambda: monitor.followup(session_id, req))
    try:
        return monitor.followup(session_id, req)
    except LLMConfigurationError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.post("/api/sessions/{session_id}/next-search")
def propose_next_search(session_id: str, monitor: Monitor) -> MonitoringSession:
    try:
        return monitor.propose_next_search(session_id)
    except LLMConfigurationError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.post("/api/sessions/{session_id}/analysis-actions")
def propose_analysis_action(
    session_id: str, req: AnalysisRequest, monitor: Monitor
) -> MonitoringSession:
    try:
        return monitor.propose_analysis(session_id, req)
    except LLMConfigurationError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.exception_handler(SessionNotFound)
def _session_not_found(_request, _exc: SessionNotFound) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": "No existe esa sesión."})


@app.exception_handler(SessionConflict)
def _session_conflict(_request, exc: SessionConflict) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


# --- Auxiliares -----------------------------------------------------------------


def _store(settings: Settings | None = None) -> RunStore | None:
    """El almacén de corridas, o None si no hay DATABASE_URL (la API funciona igual)."""
    url = (settings or get_settings()).database_url
    return RunStore(get_engine(url)) if url else None


def _require_store() -> RunStore:
    store = _store()
    if store is None:
        raise HTTPException(
            503, "No hay base de datos configurada: el historial no está disponible"
        )
    return store


@app.exception_handler(SQLAlchemyError)
def _database_error(_request, exc: SQLAlchemyError) -> JSONResponse:
    """Errores de la base en los endpoints de historial: 503 con un mensaje claro."""
    log.error("Error de base de datos: %s", exc)
    return JSONResponse(
        status_code=503,
        content={
            "detail": "La base de datos no respondió o no tiene las tablas "
            "(¿falta correr `foco db upgrade`?)."
        },
    )


def _fail(
    store: RunStore | None, run_id: str, error: Exception, *, worker_id: str | None = None
) -> None:
    if store is None:
        return
    try:
        store.fail_run(run_id, f"{type(error).__name__}: {error}", worker_id=worker_id)
    except Exception:
        log.exception("No se pudo marcar como fallida la corrida %s", run_id)


def _settings(method: str | None = None, use_llm: bool = True) -> Settings:
    settings = get_settings(topic_model=method)
    updates: dict = {}
    if not settings.data_path.is_absolute():
        updates["data_path"] = ROOT / settings.data_path
    if os.environ.get("VERCEL"):
        # En Vercel solo /tmp es escribible
        updates["cache_dir"] = Path(tempfile.gettempdir()) / "foco-cache"
    if not use_llm:
        updates["llm_provider"] = "none"
    return settings.model_copy(update=updates)


def _llm_available(settings: Settings) -> bool:
    if settings.llm_provider == "none":
        return False
    try:
        validate_analysis_llm(settings)
    except LLMConfigurationError:
        return False
    return True
