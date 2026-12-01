"""Transporte SSE para operaciones durables del chat."""

import asyncio
import json
import logging
from collections.abc import Callable
from contextvars import ContextVar
from typing import Protocol

from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

_emit_text: ContextVar[Callable[[str], None] | None] = ContextVar("emit_monitor_text", default=None)
log = logging.getLogger(__name__)


def text_emitter() -> Callable[[str], None] | None:
    return _emit_text.get()


class SavedSession(Protocol):
    id: str


def stream_session(operation: Callable[[], SavedSession]) -> StreamingResponse:
    async def events():
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        connected = True

        def emit(name, payload):
            if connected:
                loop.call_soon_threadsafe(queue.put_nowait, (name, payload))

        def execute():
            token = _emit_text.set(lambda text: emit("text_delta", text))
            try:
                state = operation()
                emit("final", {"id": state.id})
            except Exception as exc:
                from foco_social.llm import LLMConfigurationError
                from foco_social.monitoring import SessionConflict, SessionNotFound

                if isinstance(exc, SessionConflict):
                    emit("error", {"detail": str(exc), "status": 409})
                elif isinstance(exc, SessionNotFound):
                    emit("error", {"detail": "No encontramos la sesión.", "status": 404})
                elif isinstance(exc, LLMConfigurationError):
                    emit("error", {"detail": str(exc), "status": 503})
                else:
                    log.exception("Falló la operación del chat")
                    emit(
                        "error", {"detail": "La operación del chat se interrumpió.", "status": 500}
                    )
            finally:
                _emit_text.reset(token)

        task = asyncio.create_task(run_in_threadpool(execute))
        try:
            yield ": listo\n\n"
            while True:
                try:
                    name, payload = await asyncio.wait_for(queue.get(), timeout=10)
                except asyncio.TimeoutError:
                    yield ": espera\n\n"
                    continue
                yield f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                if name in {"final", "error"}:
                    break
        finally:
            connected = False
            if task.done():
                task.result()

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
