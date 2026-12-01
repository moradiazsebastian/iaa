"""Acceso al LLM vía LangChain, con salida estructurada y caché en disco.

El proveedor se elige con LLM_PROVIDER, así cada integrante usa la API key que tenga.
La caché hace que re-ejecutar sobre los mismos datos devuelva exactamente las mismas
respuestas (los modelos actuales no aceptan temperature=0, así que esta es la vía
para obtener resultados reproducibles).
"""

import hashlib
import json
import logging
from functools import cached_property
from importlib.util import find_spec
from typing import NamedTuple, TypeVar

from langchain.chat_models import init_chat_model
from pydantic import BaseModel

from foco_social.config import ANALYSIS_TASKS, GROQ_BASE_URL, Settings
from foco_social.observability import BudgetExceeded, get_tracer

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
CACHE_MARK = "_foco_cache_v2"  # entradas de caché que guardan también el uso de tokens
OLLAMA_NUM_PREDICT = 2048  # tope de tokens de salida con Ollama (sobra para cualquier tarea)
GROQ_MAX_RETRIES = 6  # reintentos ante el límite de tokens por minuto de Groq
GROQ_MAX_TOKENS = 4096  # tope de salida (razonamiento + JSON); el plan gratuito da 8.000/min
INVALID_RESPONSE_ATTEMPTS = 3  # intentos cuando el proveedor rechaza el JSON generado


class LLMConfigurationError(RuntimeError):
    pass


class Route(NamedTuple):
    provider: str
    model: str
    base_url: str | None


def resolve_route(settings: Settings, task: str | None = None) -> Route:
    override = settings.llm_tasks.get(task) if task and settings.llm_provider != "none" else None
    provider = (override.provider if override else None) or settings.llm_provider
    if provider != settings.llm_provider:
        if not override or not override.model:
            raise LLMConfigurationError(f"{task}: indicá el modelo para {provider} en LLM_TASKS.")
        return Route(provider, override.model, None)
    return Route(
        provider,
        (override.model if override else None) or settings.llm_model,
        settings.llm_base_url,
    )


def _api_key(settings: Settings, provider: str) -> str | None:
    if provider == "groq":
        return settings.groq_api_key
    keys = {
        "anthropic": settings.anthropic_api_key,
        "openai": settings.openai_api_key,
        "google_genai": settings.google_api_key,
    }
    key = keys.get(provider)
    return key.get_secret_value() if key else None


def _validate_route(settings: Settings, route: Route, task: str | None) -> None:
    provider = route.provider
    stage = task or "LLM"
    extras = {
        "google_genai": ("langchain_google_genai", "google"),
        "ollama": ("langchain_ollama", "ollama"),
    }
    if provider in extras:
        module, extra = extras[provider]
        if find_spec(module) is None:
            raise LLMConfigurationError(
                f'{stage}: {provider} requiere pip install -e ".[{extra}]".'
            )
    key_names = {
        "anthropic": "ANTHROPIC_API_KEY",
        "openai": "OPENAI_API_KEY",
        "google_genai": "GOOGLE_API_KEY o GEMINI_API_KEY",
        "groq": "GROQ_API_KEY",
    }
    if provider in key_names and not _api_key(settings, provider):
        raise LLMConfigurationError(f"{stage}: {provider} requiere {key_names[provider]}.")


def validate_analysis_llm(settings: Settings, keywords: list[str] | None = None) -> None:
    if settings.llm_provider == "none":
        return
    for task in ANALYSIS_TASKS:
        if task == "plan_keywords" and keywords:
            continue
        if task == "refine_keywords" and (keywords or not settings.keyword_grounding):
            continue
        validate_llm_task(settings, task)


def validate_llm_task(settings: Settings, task: str) -> Route:
    route = resolve_route(settings, task)
    _validate_route(settings, route, task)
    return route


def _is_invalid_generation(error: Exception) -> bool:
    """¿La respuesta del modelo no sirvió? Groq la rechaza por no cumplir el esquema
    (`json_validate_failed`), o el modelo agotó los tokens antes de cerrar el JSON."""
    if type(error).__name__ == "LengthFinishReasonError":
        return True
    body = getattr(error, "body", None)
    code = getattr(error, "code", None)
    if isinstance(body, dict):
        detail = body.get("error", body)
        code = code or (detail.get("code") if isinstance(detail, dict) else None)
    return code == "json_validate_failed"


class LLM:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.enabled = settings.llm_provider != "none"
        self.calls = 0
        self.cache_hits = 0
        self._cache_dir = settings.cache_dir / "llm"
        self._task_models: dict[Route, object] = {}
        if settings.llm_provider == "groq" and not settings.llm_tasks and not settings.groq_api_key:
            raise ValueError("LLM_PROVIDER=groq requiere GROQ_API_KEY")

    @cached_property
    def _model(self):
        return self._build(resolve_route(self.settings)) if self.enabled else None

    def _model_for(self, route: Route, task: str | None):
        if route == resolve_route(self.settings):
            return self._model
        if route not in self._task_models:
            self._task_models[route] = self._build(route, task)
        return self._task_models[route]

    def _build(self, route: Route, task: str | None = None):
        s = self.settings
        _validate_route(s, route, task)
        provider = route.provider
        kwargs = {}
        if key := _api_key(s, provider):
            kwargs["api_key"] = key
        if provider == "anthropic":
            kwargs["max_tokens"] = 16000
            if s.llm_effort:
                kwargs["effort"] = s.llm_effort
        elif provider == "google_genai":
            kwargs["vertexai"] = False
        elif provider == "ollama":
            # Los modelos locales sí aceptan temperatura 0 y semilla
            # num_predict: un modelo chico con salida estructurada puede repetir elementos de
            # una lista sin cerrar el JSON y generar durante minutos; el tope lo corta.
            kwargs.update(
                temperature=0, seed=s.seed, num_ctx=s.llm_num_ctx, num_predict=OLLAMA_NUM_PREDICT
            )
        if provider == "groq":
            # Groq expone una API compatible con OpenAI: se usa el cliente de OpenAI
            provider = "openai"
            # El plan gratuito limita los tokens por minuto (8.000 en gpt-oss-120b): ante un
            # 429, el cliente espera lo que indica Groq y reintenta, en vez de cortar la corrida
            kwargs.update(
                base_url=GROQ_BASE_URL,
                max_retries=GROQ_MAX_RETRIES,
                # gpt-oss razona antes de responder: con poco margen, el razonamiento se come
                # los tokens y el JSON queda cortado. Esfuerzo bajo y más margen de salida.
                max_tokens=GROQ_MAX_TOKENS,
            )
            if s.llm_effort:
                kwargs["reasoning_effort"] = s.llm_effort
        if route.base_url:
            kwargs["base_url"] = route.base_url
        return init_chat_model(route.model, model_provider=provider, **kwargs)

    def structured(self, schema: type[T], system: str, user: str, task: str | None = None) -> T:
        """Llama al modelo y devuelve una instancia validada de `schema`.

        `task` nombra la llamada en la traza (p. ej. "label_topics"). Si la corrida superó
        MAX_COST_USD, lanza `BudgetExceeded` en vez de llamar al modelo; los aciertos de
        caché siguen permitidos porque no cuestan nada.
        """
        if not self.enabled:
            raise RuntimeError("LLM deshabilitado (LLM_PROVIDER=none)")

        s = self.settings
        route = resolve_route(s, task)
        tracer = get_tracer()
        key = self._cache_key(schema, system, user, task)
        path = self._cache_dir / f"{key}.json"
        with tracer.span(
            f"llm.{task or schema.__name__}",
            "llm",
            task=task,
            provider=route.provider,
            model=route.model,
        ) as span:
            # Sin set_input: ese resumen truncaría también los prompts completos
            span.input.update(
                schema=schema.__name__, system=tracer.prompt(system), user=tracer.prompt(user)
            )

            if s.llm_cache and path.exists():
                self.cache_hits += 1
                result, usage = self._read_cache(schema, path)
                tracer.record_usage(span, route.provider, route.model, *usage, cache_hit=True)
                span.set_output(result=result.model_dump_json())
                return result

            if tracer.budget_exceeded:
                tracer.event(
                    "budget_exceeded", spent_usd=tracer.total_cost_usd, limit=tracer.max_cost_usd
                )
                raise BudgetExceeded(
                    f"Presupuesto agotado: USD {tracer.total_cost_usd:.4f} de {tracer.max_cost_usd}"
                )

            self.calls += 1
            log.info("LLM call #%d (%s)", self.calls, task or schema.__name__)
            # Groq: modo estricto, para que el modelo solo pueda generar JSON que cumpla el
            # esquema (sin él, Groq valida después y rechaza la respuesta con un error 400)
            extra = {"strict": True} if route.provider == "groq" else {}
            runnable = self._model_for(route, task).with_structured_output(
                schema, method="json_schema", include_raw=True, **extra
            )
            out = self._invoke(runnable, [("system", system), ("human", user)])
            usage = getattr(out["raw"], "usage_metadata", None) or {}
            tokens = (usage.get("input_tokens", 0), usage.get("output_tokens", 0))
            tracer.record_usage(span, route.provider, route.model, *tokens)
            # Con include_raw=True los errores de parseo se devuelven en vez de lanzarse
            result = out["parsed"]
            if out.get("parsing_error") or result is None:
                raise ValueError(f"Respuesta del LLM inválida: {out.get('parsing_error')}")
            span.set_output(result=result.model_dump_json())

            if s.llm_cache:
                path.parent.mkdir(parents=True, exist_ok=True)
                entry = {CACHE_MARK: 1, "result": result.model_dump(mode="json"), "usage": tokens}
                path.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
            return result

    def stream_text(self, system: str, user: str, emit, *, task: str) -> str:
        route = resolve_route(self.settings, task)
        tracer = get_tracer()
        with tracer.span(
            f"llm.{task}.narration", "llm", task=task, provider=route.provider, model=route.model
        ) as span:
            self.calls += 1
            model = self._model_for(route, task)
            options = {
                "openai": {"max_completion_tokens": 512, "stream_usage": True},
                "groq": {"max_completion_tokens": 1024},
                "anthropic": {"max_tokens": 512},
                "google_genai": {"max_output_tokens": 512},
                "ollama": {"num_predict": 512},
            }
            parts = []
            usage = {"input_tokens": 0, "output_tokens": 0}
            try:
                for chunk in model.stream(
                    [("system", system), ("human", user)], **options[route.provider]
                ):
                    for key in usage:
                        usage[key] += (chunk.usage_metadata or {}).get(key, 0)
                    for block in chunk.content_blocks:
                        if block["type"] == "text" and (text := block.get("text")):
                            parts.append(text)
                            emit(text)
            finally:
                if any(usage.values()):
                    tracer.record_usage(
                        span,
                        route.provider,
                        route.model,
                        usage["input_tokens"],
                        usage["output_tokens"],
                    )
            return "".join(parts).strip()

    @staticmethod
    def _invoke(runnable, messages):
        """Llama al modelo. Si el proveedor rechaza la respuesta por no cumplir el esquema
        (Groq: `json_validate_failed`, intermitente con gpt-oss-20b), reintenta; si sigue
        fallando, lanza ValueError como cualquier respuesta inválida."""
        for attempt in range(1, INVALID_RESPONSE_ATTEMPTS + 1):
            try:
                return runnable.invoke(messages)
            except Exception as e:
                if not _is_invalid_generation(e):
                    raise
                log.warning("Respuesta inválida del proveedor (intento %d): %s", attempt, e)
                if attempt == INVALID_RESPONSE_ATTEMPTS:
                    raise ValueError(f"Respuesta del LLM inválida: {e}") from e
        raise AssertionError("inalcanzable")

    @staticmethod
    def _read_cache(schema: type[T], path) -> tuple[T, tuple[int, int]]:
        """Devuelve (respuesta, (tokens_in, tokens_out)). Las entradas anteriores a la
        observabilidad solo tienen la respuesta: su uso queda en (0, 0)."""
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get(CACHE_MARK):
            return schema.model_validate(data["result"]), tuple(data["usage"])
        return schema.model_validate(data), (0, 0)

    def _cache_key(
        self, schema: type[BaseModel], system: str, user: str, task: str | None = None
    ) -> str:
        route = resolve_route(self.settings, task)
        parts = [
            route.provider,
            route.model,
            self.settings.llm_effort,
            schema.model_json_schema(),
            system,
            user,
        ]
        if route.base_url:
            parts.append(route.base_url)
        payload = json.dumps(parts, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
