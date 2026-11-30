"""Transporte común de preguntas cerradas para las dos APIs Decisions."""

import httpx

from foco_social.config import Settings
from foco_social.llm import LLMConfigurationError
from foco_social.observability import BudgetExceeded, get_tracer

DECISION_MODELS = {"openai": "gpt-6-luna", "google_genai": "gemini-decision-1"}
ENDPOINTS = {
    "openai": "https://api.openai.com/v1/decisions",
    "google_genai": "https://generativelanguage.googleapis.com/v1beta/decisions",
}


class DecisionError(ValueError):
    pass


def decision_key(settings: Settings, provider: str) -> str:
    key = settings.openai_api_key if provider == "openai" else settings.google_api_key
    if not key:
        name = "OPENAI_API_KEY" if provider == "openai" else "GOOGLE_API_KEY o GEMINI_API_KEY"
        raise LLMConfigurationError(f"classify_tweets: Decisions requiere {name}.")
    return key.get_secret_value()


def decide(
    provider: str,
    key: str,
    evidence: str,
    questions: dict[str, tuple[str, dict[str, str]]],
) -> dict[str, str]:
    model = DECISION_MODELS[provider]
    tracer = get_tracer()
    if tracer.budget_exceeded:
        raise BudgetExceeded("Presupuesto agotado antes de clasificar mensajes.")
    if provider == "openai":
        request = [
            {
                "name": name,
                "type": "choice",
                "instructions": instructions,
                "choices": [
                    {"value": value, "description": label} for value, label in choices.items()
                ],
            }
            for name, (instructions, choices) in questions.items()
        ]
        headers = {"Authorization": f"Bearer {key}"}
    else:
        request = {
            name: {"type": "choice", "instructions": instructions, "criteria": choices}
            for name, (instructions, choices) in questions.items()
        }
        headers = {"x-goog-api-key": key}

    with tracer.span(
        "llm.classify_tweets",
        "llm",
        task="classify_tweets",
        provider=provider,
        model=f"decisions/{model}",
        endpoint="decisions",
    ) as span:
        span.set_input(questions=len(questions))
        try:
            response = httpx.post(
                ENDPOINTS[provider],
                headers=headers,
                timeout=30,
                json={"model": model, "input": evidence, "questions": request},
            )
            response.raise_for_status()
            result = response.json()
            usage = result["usage"]
            token_field = "input_tokens" if provider == "openai" else "total_input_tokens"
            tokens = int(usage[token_field])
            tracer.record_usage(span, provider, f"decisions/{model}", tokens, 0)
            answers = (
                {a["name"]: a for a in result["answers"]}
                if provider == "openai"
                else result["answers"]
            )
            if len(result["answers"]) != len(answers) or answers.keys() != questions.keys():
                raise DecisionError("Decisions no devolvió exactamente las preguntas enviadas.")
            choices = {}
            for name, answer in answers.items():
                choice = answer.get("choice")
                if choice not in questions[name][1]:
                    raise DecisionError("Decisions devolvió una opción ambigua o no válida.")
                choices[name] = choice
            span.set_output(answers=len(choices))
            return choices
        except httpx.HTTPStatusError as exc:
            raise DecisionError(f"Decisions devolvió HTTP {exc.response.status_code}.") from None
        except httpx.RequestError:
            raise DecisionError("No se pudo conectar con Decisions.") from None
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, DecisionError):
                raise
            raise DecisionError("No se pudo interpretar la respuesta de Decisions.") from None
