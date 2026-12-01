"""Supervisor de corridas durables. Cada análisis corre en un proceso cancelable."""

import argparse
import logging
import multiprocessing
import signal
from importlib.util import find_spec
from threading import Event
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from foco_social.api import RunRequest, _execute_run, _settings
from foco_social.db import DatabaseSink, RunStore, get_engine
from foco_social.llm import validate_analysis_llm
from foco_social.monitoring import (
    MONITORING_BERTOPIC,
    SessionConflict,
    SessionStore,
)
from foco_social.monitoring_explorer import EXPLORER_CAPABILITY, explorer_available
from foco_social.monitoring_worker import (
    claim_monitoring_job,
    execute_monitoring_job,
    expire_monitoring_job,
    fail_monitoring_job,
)

log = logging.getLogger(__name__)
POLL_SECONDS = 2
HEARTBEAT_SECONDS = 10


def execute_job(database_url: str, worker_id: str, job: dict) -> None:
    store = RunStore(get_engine(database_url))
    run_id = job["id"]
    if not store.worker_owns_run(run_id, worker_id):
        return
    try:
        request = RunRequest.model_validate(job["params"])
        settings = _settings(request.method, request.use_llm)
        if settings.llm_provider != job["params"]["_provider"]:
            raise ValueError(
                "La configuración del proveedor cambió desde que se encoló la corrida."
            )
        if job["llm_model"]:
            settings = settings.model_copy(update={"llm_model": job["llm_model"]})
            validate_analysis_llm(settings, request.keywords)
        _execute_run(request, settings, run_id, store, DatabaseSink(store), worker_id=worker_id)
    except HTTPException as exc:
        store.fail_run(run_id, str(exc.detail), worker_id=worker_id)
    except (RuntimeError, ValueError) as exc:
        store.fail_run(run_id, str(exc), worker_id=worker_id)


def execute_session_job(database_url: str, worker_id: str, job: dict) -> None:
    store = SessionStore(get_engine(database_url), job["owner_id"])
    state, revision = store.load(job["id"])
    if not state.worker_job or state.worker_job.claimed_by != worker_id:
        return
    try:
        if not expire_monitoring_job(store, state, revision):
            execute_monitoring_job(store, state, revision, _settings(use_llm=False))
    except SessionConflict as exc:
        state, revision = store.load(job["id"])
        if state.worker_job and state.worker_job.claimed_by == worker_id:
            fail_monitoring_job(store, state, revision, str(exc))


def supervise_job(
    store,
    database_url: str,
    worker_id: str,
    methods: list[str],
    job: dict,
    stop: Event,
    max_seconds: int,
) -> None:
    session_mode = "owner_id" in job
    process = multiprocessing.get_context("spawn").Process(
        target=execute_session_job if session_mode else execute_job,
        args=(database_url, worker_id, job),
    )
    process.start()
    run_id = job["id"]
    deadline = monotonic() + max_seconds
    next_heartbeat = 0.0
    session_store = SessionStore(store.engine, job["owner_id"]) if session_mode else None

    def owns_job() -> bool:
        if session_store:
            state, revision = session_store.load(run_id)
            return bool(
                state.worker_job
                and state.worker_job.claimed_by == worker_id
                and not expire_monitoring_job(session_store, state, revision)
            )
        return store.worker_owns_run(run_id, worker_id)

    def fail_job(reason: str) -> None:
        if session_store:
            state, revision = session_store.load(run_id)
            if state.worker_job and state.worker_job.claimed_by == worker_id:
                fail_monitoring_job(session_store, state, revision, reason)
        else:
            store.fail_run(run_id, reason, worker_id=worker_id)

    try:
        while process.is_alive():
            if not owns_job():
                break
            if stop.is_set() or monotonic() >= deadline:
                reason = (
                    "El worker se apagó durante la ejecución."
                    if stop.is_set()
                    else "La corrida superó el tiempo máximo del worker."
                )
                fail_job(reason)
                break
            if monotonic() >= next_heartbeat:
                store.heartbeat(worker_id, methods)
                next_heartbeat = monotonic() + HEARTBEAT_SECONDS
            stop.wait(POLL_SECONDS)
        fail_job("El proceso de análisis terminó sin guardar el resultado.")
    except SessionConflict:
        log.info("El estado de la sesión cambió mientras el worker ejecutaba la corrida.")
    finally:
        if process.is_alive():
            process.terminate()
        process.join(5)
        if process.is_alive():
            process.kill()
            process.join()
        process.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--once", action="store_true", help="Reclama como máximo una corrida y sale."
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    settings = _settings()
    if not settings.database_url:
        parser.error("Configurá DATABASE_URL para ejecutar el worker.")
    database_url = settings.database_url
    store = RunStore(get_engine(database_url))
    methods = ["kmeans", "lda"]
    if find_spec("bertopic"):
        methods.extend(["bertopic", MONITORING_BERTOPIC])
    if explorer_available():
        methods.append(EXPLORER_CAPABILITY)
    worker_id = uuid4().hex
    stop = Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    log.info("Worker iniciado: %s", ", ".join(methods))
    next_heartbeat = 0.0
    try:
        while not stop.is_set():
            try:
                if monotonic() >= next_heartbeat:
                    store.heartbeat(worker_id, methods)
                    store.expire_worker_runs()
                    next_heartbeat = monotonic() + HEARTBEAT_SECONDS
                job = claim_monitoring_job(store.engine, worker_id, methods)
                if job is None:
                    job = store.claim_run(worker_id, methods)
                if job:
                    supervise_job(
                        store,
                        database_url,
                        worker_id,
                        methods,
                        job,
                        stop,
                        settings.analysis_worker_max_seconds,
                    )
            except SQLAlchemyError:
                log.warning("No se pudo acceder a la cola de análisis.")
                if args.once:
                    raise
            if args.once:
                break
            stop.wait(POLL_SECONDS)
    finally:
        try:
            store.retire_worker(worker_id)
        except SQLAlchemyError:
            log.warning("La presencia del worker vencerá automáticamente.")


if __name__ == "__main__":
    main()
