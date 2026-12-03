"""Configuración global, leída de variables de entorno / .env."""

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

Provider = Literal["anthropic", "openai", "google_genai", "ollama", "groq", "none"]
ANALYSIS_TASKS = ("plan_keywords", "refine_keywords", "label_topics", "reassign")
DEFAULT_TWITTERAPI_REQUEST_INTERVAL_S = 5.1
LLMTask = Literal[
    "plan_keywords", "refine_keywords", "label_topics", "reassign", "orchestrate", "classify_tweets"
]


class TaskModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["anthropic", "openai", "google_genai", "ollama", "groq"] | None = None
    model: str | None = Field(default=None, min_length=1)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True
    )

    llm_provider: Provider = "anthropic"
    llm_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high"] | None = "low"
    llm_cache: bool = True
    llm_base_url: str | None = None  # p. ej. un servidor Ollama en otra máquina
    llm_num_ctx: int = 16384  # ventana de contexto para Ollama (su default es chico)
    llm_tasks: dict[LLMTask, TaskModel] = {}
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("GOOGLE_API_KEY", "GEMINI_API_KEY")
    )
    groq_api_key: str | None = None  # LLM_PROVIDER=groq (API compatible con OpenAI)
    twitterapi_io_api_key: SecretStr | None = None
    monitoring_x_exploration: bool = True
    twitterapi_io_min_request_interval_s: float = Field(
        DEFAULT_TWITTERAPI_REQUEST_INTERVAL_S, ge=0.05, le=25
    )

    data_path: Path = Path("data/sample/tweets.csv")
    topic_model: Literal["kmeans", "lda", "bertopic"] = "kmeans"
    subtopic_model: Literal["kmeans", "lda", "bertopic"] | None = None
    embeddings: Literal["tfidf", "sentence-transformers"] = "tfidf"  # solo para kmeans
    embedding_model: str = "paraphrase-multilingual-MiniLM-L12-v2"
    max_llm_reassign: int = 1000  # tope de mensajes dudosos que revisa el LLM por nivel
    # Keywords basadas en los datos: sondeo con las keywords iniciales y ajuste con el LLM
    keyword_grounding: bool = True
    seed: int = 42

    # Observabilidad
    trace_full_prompts: bool = False  # por defecto los prompts se guardan truncados
    max_cost_usd: float | None = None  # presupuesto por corrida; None = sin límite
    monitoring_max_cost_usd: float | None = Field(None, gt=0)
    llm_prices: dict[str, tuple[float, float]] = {}  # USD por millón de tokens (in, out)

    runs_dir: Path = Path("runs")
    cache_dir: Path = Path(".cache")

    # Base de datos (Supabase). La integración de Vercel la carga como POSTGRES_URL.
    database_url: str | None = Field(
        default=None, validation_alias=AliasChoices("DATABASE_URL", "POSTGRES_URL")
    )
    analysis_worker_enabled: bool = False
    analysis_worker_max_seconds: int = Field(3600, ge=60, le=86400)

    # Login con Supabase Auth (ver auth.py). Con alguna de las dos primeras, la API pide login.
    supabase_url: str | None = Field(
        default=None, validation_alias=AliasChoices("SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_URL")
    )
    supabase_jwt_secret: str | None = None  # solo proyectos que firman con secreto (HS256)
    allowed_emails: str = ""  # emails del equipo separados por coma

    @property
    def auth_enabled(self) -> bool:
        return bool(self.supabase_url or self.supabase_jwt_secret)

    @property
    def allowed_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.allowed_emails.split(",") if e.strip()}


GROQ_BASE_URL = "https://api.groq.com/openai/v1"

# Modelos que se pueden elegir desde la web, por proveedor (id para la API → nombre visible).
# Con otro proveedor, la web ofrece solo el LLM_MODEL configurado.
MODEL_CATALOG: dict[str, dict[str, str]] = {
    "groq": {
        "openai/gpt-oss-120b": "GPT-OSS 120B",
        "openai/gpt-oss-20b": "GPT-OSS 20B",
    },
}


def available_models(settings: Settings) -> dict[str, str]:
    """Modelos elegibles con el proveedor configurado, con LLM_MODEL primero."""
    catalog = MODEL_CATALOG.get(settings.llm_provider, {})
    models = {settings.llm_model: catalog.get(settings.llm_model, settings.llm_model)}
    return {**models, **catalog}


def get_settings(**overrides) -> Settings:
    return Settings(**{k: v for k, v in overrides.items() if v is not None})
