import json
from types import SimpleNamespace

import pytest

from foco_social import llm as llm_module
from foco_social.config import Settings
from foco_social.llm import LLM, LLMConfigurationError, Route, resolve_route, validate_analysis_llm
from foco_social.observability import MemorySink, Tracer, use_tracer
from foco_social.schemas import SearchPlan


def test_model_by_task_loads_from_environment_and_keeps_endpoints_isolated(monkeypatch):
    monkeypatch.setenv(
        "LLM_TASKS",
        '{"plan_keywords":{"model":"fast"},"label_topics":{"provider":"google_genai","model":"gemini"}}',
    )
    config = Settings(
        _env_file=None,
        llm_provider="openai",
        llm_model="default",
        llm_base_url="https://proxy.test",
    )
    assert resolve_route(config, "plan_keywords") == Route("openai", "fast", "https://proxy.test")
    assert resolve_route(config, "label_topics") == Route("google_genai", "gemini", None)
    assert resolve_route(config, "reassign") == Route("openai", "default", "https://proxy.test")


def test_mixed_route_uses_actual_provider_for_clients_cache_and_costs(monkeypatch, tmp_path):
    builds = []

    def build(model, *, model_provider, **kwargs):
        builds.append((model_provider, model, kwargs))

        def configure(schema, *, method, include_raw):
            assert method == "json_schema" and include_raw
            return SimpleNamespace(
                invoke=lambda _: {
                    "raw": SimpleNamespace(
                        usage_metadata={"input_tokens": 1000, "output_tokens": 0}
                    ),
                    "parsed": schema(keywords=[model_provider]),
                    "parsing_error": None,
                }
            )

        return SimpleNamespace(with_structured_output=configure)

    monkeypatch.setattr(llm_module, "init_chat_model", build)
    monkeypatch.setattr(llm_module, "find_spec", lambda _: True)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-google")
    config = Settings(
        _env_file=None,
        llm_provider="openai",
        llm_model="same-id",
        openai_api_key="fake-openai",
        llm_tasks={"label_topics": {"provider": "google_genai", "model": "same-id"}},
        cache_dir=tmp_path,
    )
    llm = LLM(config)
    sink = MemorySink()
    tracer = Tracer(
        "mixed", sink, prices={"openai:same-id": (1, 0), "google_genai:same-id": (2, 0)}
    )
    with use_tracer(tracer):
        assert llm.structured(SearchPlan, "s", "u", "plan_keywords").keywords == ["openai"]
        assert llm.structured(SearchPlan, "s", "u", "label_topics").keywords == ["google_genai"]
        assert llm.structured(SearchPlan, "s", "another", "label_topics").keywords == [
            "google_genai"
        ]
        llm.structured(SearchPlan, "s", "u", "label_topics")
    assert builds == [
        ("openai", "same-id", {"api_key": "fake-openai"}),
        ("google_genai", "same-id", {"api_key": "fake-google", "vertexai": False}),
    ]
    assert tracer.total_cost_usd == pytest.approx(0.005)
    assert sink.spans[-1]["cache_hit"]
    assert sink.spans[-1]["attributes"]["provider"] == "google_genai"


def test_preflight_reports_the_stage_and_skips_unused_keyword_routes(monkeypatch):
    monkeypatch.setattr(llm_module, "find_spec", lambda _: None)
    config = Settings(
        _env_file=None,
        llm_provider="anthropic",
        anthropic_api_key="fake-anthropic",
        llm_tasks={"plan_keywords": {"provider": "google_genai", "model": "gemini"}},
    )
    with pytest.raises(LLMConfigurationError, match=r"plan_keywords.*\[google\]"):
        validate_analysis_llm(config)
    validate_analysis_llm(config, ["debate"])


def test_disabled_provider_ignores_task_overrides():
    config = Settings(
        _env_file=None, llm_provider="none", llm_tasks={"label_topics": {"provider": "openai"}}
    )
    validate_analysis_llm(config)
    with pytest.raises(RuntimeError, match="deshabilitado"):
        LLM(config).structured(SearchPlan, "s", "u", "label_topics")


def test_api_reports_missing_credentials_for_task_and_can_run_offline(
    sample_csv, tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient

    from foco_social.api import app

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATA_PATH", str(sample_csv))
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "fake-openai")
    monkeypatch.setenv("LLM_TASKS", '{"label_topics":{"provider":"anthropic","model":"claude"}}')
    client = TestClient(app)
    request = {"theme": "elecciones", "keywords": ["debate", "encuesta"], "n_topics": 2, "depth": 1}
    assert client.get("/api/options").json()["llm_available"] is False
    response = client.post("/api/runs", json=request)
    assert response.status_code == 503
    assert "label_topics: anthropic requiere ANTHROPIC_API_KEY" in response.json()["detail"]
    assert client.post("/api/runs", json={**request, "use_llm": False}).status_code == 200


def test_run_report_does_not_store_credentials_or_endpoints(settings, tmp_path):
    from foco_social.runner import AnalysisResult, save_run

    config = settings.model_copy(
        update={
            "groq_api_key": "fake-secret",
            "database_url": "postgresql://user:fake-secret@host/db",
            "llm_base_url": "https://user:fake-secret@host",
            "supabase_jwt_secret": "fake-secret",
        }
    )
    result = AnalysisResult(
        params={"theme": "Boca"},
        keywords=["Boca"],
        topics=[],
        assignments={},
        texts={},
        stats={"n_tweets": 0, "seconds": 0, "llm_calls": 0, "llm_cache_hits": 0},
    )
    save_run(result, config, tmp_path)
    report = (tmp_path / "config.json").read_text(encoding="utf-8")
    assert "fake-secret" not in report
    assert json.loads(report)["settings"]["llm_provider"] == "none"
