import pytest

from foco_social import cli
from foco_social.config import Settings
from foco_social.evaluation.synthetic import generate

# Variables del .env del desarrollador que los tests nunca deben ver: con ellas, un test
# podría escribir en la base de producción o llamar a un LLM pago.
REAL_ENV = [
    "DATABASE_URL",
    "POSTGRES_URL",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GROQ_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "SUPABASE_URL",
    "NEXT_PUBLIC_SUPABASE_URL",
    "SUPABASE_JWT_SECRET",
    "ALLOWED_EMAILS",
]


@pytest.fixture(autouse=True)
def isolate_from_real_env(monkeypatch):
    for name in REAL_ENV:
        monkeypatch.delenv(name, raising=False)
    # `foco` carga el .env buscando hacia arriba desde el código: en los tests, no
    monkeypatch.setattr(cli, "load_dotenv", lambda *args, **kwargs: False)


@pytest.fixture(scope="session")
def sample_csv(tmp_path_factory):
    path = tmp_path_factory.mktemp("data") / "tweets.csv"
    generate(per_subtopic=20, seed=0).to_csv(path, index=False)
    return path


@pytest.fixture
def settings(sample_csv, tmp_path):
    return Settings(
        _env_file=None,
        llm_provider="none",
        data_path=sample_csv,
        runs_dir=tmp_path / "runs",
        cache_dir=tmp_path / "cache",
    )
