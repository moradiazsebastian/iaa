"""Trazas de ejecución: cada paso de una corrida queda registrado como un span.

Un span tiene id, padre, nombre, tipo (`run`, `node`, `llm`, `retrieval`, `clustering`
o `event`), tiempos, estado, resúmenes de entrada y salida, y para las llamadas al LLM
tokens, costo y si la respuesta salió de caché.

El tracer activo viaja en un `contextvar`: el código instrumentado llama a
`get_tracer().span(...)` sin recibirlo por parámetro, y cada span nuevo queda como hijo
del que está abierto. Sin tracer activo, `get_tracer()` devuelve uno que no hace nada.

Dónde se escriben los spans lo decide el destino (`Sink`): un archivo JSONL para la CLI,
memoria para los tests, y más adelante la base de datos para la web.
"""

import contextvars
import json
import logging
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Protocol

log = logging.getLogger(__name__)

SpanKind = Literal["run", "node", "llm", "retrieval", "clustering", "event"]

# Precios en USD por millón de tokens (entrada, salida). Cambian: revisarlos en la página
# de cada proveedor y pisarlos con LLM_PRICES en .env si hace falta.
DEFAULT_PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    # Groq: precio de lista; en su plan gratuito no se cobra, pero sirve de referencia
    "openai/gpt-oss-120b": (0.15, 0.60),
    "openai/gpt-oss-20b": (0.075, 0.30),
    "openai:decisions/gpt-6-luna": (0.10, 0.0),
    "google_genai:decisions/gemini-decision-1": (0.10, 0.0),
}
FREE_PROVIDERS = {"ollama", "none"}

PREVIEW_CHARS = 500


# --- Span ------------------------------------------------------------------------


@dataclass
class Span:
    run_id: str
    name: str
    kind: SpanKind
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:16])
    parent_id: str | None = None
    started_at: str = ""
    ended_at: str = ""
    duration_ms: float = 0.0
    status: Literal["ok", "error"] = "ok"
    error: str | None = None
    input: dict[str, Any] = field(default_factory=dict)
    output: dict[str, Any] = field(default_factory=dict)
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float | None = None
    cache_hit: bool = False
    attributes: dict[str, Any] = field(default_factory=dict)

    def set_input(self, **values: Any) -> None:
        self.input.update({k: summarize(v) for k, v in values.items()})

    def set_output(self, **values: Any) -> None:
        self.output.update({k: summarize(v) for k, v in values.items()})

    def set_attributes(self, **values: Any) -> None:
        self.attributes.update(values)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# --- Destinos --------------------------------------------------------------------


class Sink(Protocol):
    def emit(self, span: dict[str, Any]) -> None: ...

    def close(self) -> None: ...


class NullSink:
    def emit(self, span: dict[str, Any]) -> None:
        pass

    def close(self) -> None:
        pass


class MemorySink:
    """Guarda los spans en una lista. Para tests y para el visor."""

    def __init__(self) -> None:
        self.spans: list[dict[str, Any]] = []

    def emit(self, span: dict[str, Any]) -> None:
        self.spans.append(span)

    def close(self) -> None:
        pass


class JsonlSink:
    """Un span por línea en `path`. Escribe y vacía el buffer en cada span, así la traza
    sobrevive aunque la corrida se corte a la mitad."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._file = path.open("a", encoding="utf-8")
        self._lock = threading.Lock()

    def emit(self, span: dict[str, Any]) -> None:
        line = json.dumps(span, ensure_ascii=False, default=str)
        with self._lock:
            self._file.write(line + "\n")
            self._file.flush()

    def close(self) -> None:
        self._file.close()


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Lee una traza escrita por `JsonlSink`. Ignora una última línea cortada."""
    spans = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            spans.append(json.loads(line))
        except json.JSONDecodeError:
            log.warning("Línea inválida en %s (¿corrida interrumpida?)", path)
    return spans


# --- Tracer ----------------------------------------------------------------------


_current_span: contextvars.ContextVar[Span | None] = contextvars.ContextVar(
    "current_span", default=None
)


class BudgetExceeded(RuntimeError):
    """Se superó MAX_COST_USD."""


class Tracer:
    def __init__(
        self,
        run_id: str,
        sink: Sink | None = None,
        prices: dict[str, tuple[float, float]] | None = None,
        full_prompts: bool = False,
        max_cost_usd: float | None = None,
    ) -> None:
        self.run_id = run_id
        self.sink = sink or NullSink()
        self.prices = {**DEFAULT_PRICES, **(prices or {})}
        self.full_prompts = full_prompts
        self.max_cost_usd = max_cost_usd
        self.total_cost_usd = 0.0
        self.total_tokens_in = 0
        self.total_tokens_out = 0
        self._current = _current_span
        self._lock = threading.Lock()
        self._unpriced: set[str] = set()
        self.degraded = False  # algún paso usó su alternativa sin LLM (evento `degraded`)

    @property
    def enabled(self) -> bool:
        return True

    @property
    def budget_exceeded(self) -> bool:
        return self.max_cost_usd is not None and self.total_cost_usd >= self.max_cost_usd

    def current_span(self) -> Span | None:
        return self._current.get()

    @contextmanager
    def span(self, name: str, kind: SpanKind, **attributes: Any) -> Iterator[Span]:
        """Abre un span hijo del span actual. Si el bloque lanza una excepción, el span
        queda con estado `error` y la excepción se propaga."""
        parent = self._current.get()
        span = Span(
            run_id=self.run_id,
            name=name,
            kind=kind,
            parent_id=parent.id if parent else None,
            started_at=_now(),
            attributes=dict(attributes),
        )
        token = self._current.set(span)
        start = time.perf_counter()
        try:
            yield span
        except BaseException as e:
            span.status = "error"
            span.error = f"{type(e).__name__}: {e}"[:PREVIEW_CHARS]
            raise
        finally:
            span.duration_ms = round((time.perf_counter() - start) * 1000, 2)
            span.ended_at = _now()
            self._current.reset(token)
            self.sink.emit(span.to_dict())

    def event(self, name: str, **data: Any) -> None:
        """Registra algo que pasó en un instante (p. ej. se alcanzó un tope)."""
        if name == "degraded":
            self.degraded = True
        parent = self._current.get()
        now = _now()
        span = Span(
            run_id=self.run_id,
            name=name,
            kind="event",
            parent_id=parent.id if parent else None,
            started_at=now,
            ended_at=now,
            attributes={k: summarize(v) for k, v in data.items()},
        )
        self.sink.emit(span.to_dict())

    def record_usage(
        self,
        span: Span,
        provider: str,
        model: str,
        tokens_in: int,
        tokens_out: int,
        cache_hit: bool = False,
    ) -> None:
        """Anota tokens y costo de una llamada al LLM y los suma al total de la corrida.

        En un acierto de caché no se gasta nada: el costo que se habría pagado queda en
        `attributes["saved_cost_usd"]`.
        """
        cost = self.cost(provider, model, tokens_in, tokens_out)
        span.set_attributes(provider=provider, model=model)
        span.cache_hit = cache_hit
        if cache_hit:
            span.set_attributes(saved_cost_usd=cost)
            span.cost_usd = 0.0
            return
        span.tokens_in, span.tokens_out, span.cost_usd = tokens_in, tokens_out, cost
        with self._lock:
            self.total_tokens_in += tokens_in
            self.total_tokens_out += tokens_out
            self.total_cost_usd += cost or 0.0

    def cost(self, provider: str, model: str, tokens_in: int, tokens_out: int) -> float | None:
        """Costo en USD, o None si el modelo no está en la tabla de precios."""
        if provider in FREE_PROVIDERS:
            return 0.0
        price = self.prices.get(f"{provider}:{model}", self.prices.get(model))
        if price is None:
            key = f"{provider}:{model}"
            if key not in self._unpriced:
                self._unpriced.add(key)
                log.warning("Sin precio para %s: el costo de la traza queda incompleto", key)
            return None
        return round((tokens_in * price[0] + tokens_out * price[1]) / 1_000_000, 6)

    def prompt(self, text: str) -> str:
        """El prompt tal como se guarda en la traza: truncado salvo TRACE_FULL_PROMPTS."""
        return text if self.full_prompts else truncate(text)

    def close(self) -> None:
        self.sink.close()


class NullTracer(Tracer):
    """Tracer que no registra nada: lo que devuelve `get_tracer()` sin traza activa."""

    def __init__(self) -> None:
        super().__init__(run_id="", sink=NullSink())

    @property
    def enabled(self) -> bool:
        return False


_NULL_TRACER = NullTracer()
_active_tracer: contextvars.ContextVar[Tracer] = contextvars.ContextVar(
    "active_tracer", default=_NULL_TRACER
)


def get_tracer() -> Tracer:
    return _active_tracer.get()


@contextmanager
def use_tracer(tracer: Tracer) -> Iterator[Tracer]:
    """Activa `tracer` para el código que corre dentro del bloque."""
    token = _active_tracer.set(tracer)
    try:
        yield tracer
    finally:
        _active_tracer.reset(token)


# --- Resúmenes -------------------------------------------------------------------


def truncate(text: str, limit: int = PREVIEW_CHARS) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}… [+{len(text) - limit} caracteres]"


def summarize(value: Any) -> Any:
    """Versión corta de un valor para guardar en la traza: nunca listas ni textos enteros."""
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return truncate(value)
    if isinstance(value, dict):
        return {"type": "dict", "len": len(value)}
    if isinstance(value, list | tuple | set):
        return {"type": type(value).__name__, "len": len(value)}
    return truncate(repr(value))


def _now() -> str:
    # Microsegundos: con milisegundos, un nodo y su primer hijo suelen empatar
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")
