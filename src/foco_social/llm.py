"""Acceso al LLM vía LangChain, con salida estructurada y caché en disco.

El proveedor se elige con LLM_PROVIDER, así cada integrante usa la API key que tenga.
La caché hace que re-ejecutar sobre los mismos datos devuelva exactamente las mismas
respuestas (los modelos actuales no aceptan temperature=0, así que esta es la vía
para obtener resultados reproducibles).
"""

import hashlib
import json
import logging
from typing import TypeVar

from langchain.chat_models import init_chat_model
from pydantic import BaseModel

from foco_social.config import GROQ_BASE_URL, Settings
from foco_social.observability import BudgetExceeded, get_tracer

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
CACHE_MARK = "_foco_cache_v2"  # entradas de caché que guardan también el uso de tokens
OLLAMA_NUM_PREDICT = 2048  # tope de tokens de salida con Ollama (sobra para cualquier tarea)
GROQ_MAX_RETRIES = 6  # reintentos ante el límite de tokens por minuto de Groq
GROQ_MAX_TOKENS = 4096  # tope de salida (razonamiento + JSON); el plan gratuito da 8.000/min
INVALID_RESPONSE_ATTEMPTS = 3  # intentos cuando el proveedor rechaza el JSON generado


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
        self._model = self._build() if self.enabled else None

    def _build(self):
        s = self.settings
        kwargs = {}
        if s.llm_provider == "anthropic":
            kwargs["max_tokens"] = 16000
            if s.llm_effort:
                kwargs["effort"] = s.llm_effort
        elif s.llm_provider == "ollama":
            # Los modelos locales sí aceptan temperatura 0 y semilla
            # num_predict: un modelo chico con salida estructurada puede repetir elementos de
            # una lista sin cerrar el JSON y generar durante minutos; el tope lo corta.
            kwargs.update(
                temperature=0, seed=s.seed, num_ctx=s.llm_num_ctx, num_predict=OLLAMA_NUM_PREDICT
            )
        provider = s.llm_provider
        if provider == "groq":
            # Groq expone una API compatible con OpenAI: se usa el cliente de OpenAI
            if not s.groq_api_key:
                raise ValueError("LLM_PROVIDER=groq requiere GROQ_API_KEY")
            provider = "openai"
            # El plan gratuito limita los tokens por minuto (8.000 en gpt-oss-120b): ante un
            # 429, el cliente espera lo que indica Groq y reintenta, en vez de cortar la corrida
            kwargs.update(
                base_url=GROQ_BASE_URL,
                api_key=s.groq_api_key,
                max_retries=GROQ_MAX_RETRIES,
                # gpt-oss razona antes de responder: con poco margen, el razonamiento se come
                # los tokens y el JSON queda cortado. Esfuerzo bajo y más margen de salida.
                max_tokens=GROQ_MAX_TOKENS,
            )
            if s.llm_effort:
                kwargs["reasoning_effort"] = s.llm_effort
        if s.llm_base_url:
            kwargs["base_url"] = s.llm_base_url
        return init_chat_model(s.llm_model, model_provider=provider, **kwargs)

    def structured(self, schema: type[T], system: str, user: str, task: str | None = None) -> T:
        """Llama al modelo y devuelve una instancia validada de `schema`.

        `task` nombra la llamada en la traza (p. ej. "label_topics"). Si la corrida superó
        MAX_COST_USD, lanza `BudgetExceeded` en vez de llamar al modelo; los aciertos de
        caché siguen permitidos porque no cuestan nada.
        """
        if not self.enabled:
            raise RuntimeError("LLM deshabilitado (LLM_PROVIDER=none)")

        s = self.settings
        tracer = get_tracer()
        key = self._cache_key(schema, system, user)
        path = self._cache_dir / f"{key}.json"
        with tracer.span(f"llm.{task or schema.__name__}", "llm", task=task) as span:
            # Sin set_input: ese resumen truncaría también los prompts completos
            span.input.update(
                schema=schema.__name__, system=tracer.prompt(system), user=tracer.prompt(user)
            )

            if s.llm_cache and path.exists():
                self.cache_hits += 1
                result, usage = self._read_cache(schema, path)
                tracer.record_usage(span, s.llm_provider, s.llm_model, *usage, cache_hit=True)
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
            extra = {"strict": True} if s.llm_provider == "groq" else {}
            runnable = self._model.with_structured_output(
                schema, method="json_schema", include_raw=True, **extra
            )
            out = self._invoke(runnable, [("system", system), ("human", user)])
            usage = getattr(out["raw"], "usage_metadata", None) or {}
            tokens = (usage.get("input_tokens", 0), usage.get("output_tokens", 0))
            tracer.record_usage(span, s.llm_provider, s.llm_model, *tokens)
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

    def _cache_key(self, schema: type[BaseModel], system: str, user: str) -> str:
        s = self.settings
        payload = json.dumps(
            [s.llm_provider, s.llm_model, s.llm_effort, schema.model_json_schema(), system, user],
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
