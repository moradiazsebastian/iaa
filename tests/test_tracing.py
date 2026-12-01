"""Instrumentación de punta a punta: corrida completa con un modelo falso que reporta tokens."""

import json
import re

import pytest
from langchain_core.messages import AIMessage
from langgraph.errors import GraphRecursionError

from foco_social import runner
from foco_social.cli import main
from foco_social.llm import LLM
from foco_social.observability import MemorySink
from foco_social.schemas import Assignment, Assignments, SearchPlan, TopicLabel, TopicLabels
from foco_social.sources import StaticSource
from foco_social.trace_view import render_tree, summarize_trace

KEYWORDS = ["debate", "encuesta", "fraude", "voto", "inflacion", "candidato"]
USAGE = {"input_tokens": 1_000, "output_tokens": 100, "total_tokens": 1_100}


def fake_response(schema, user):
    if schema is SearchPlan:
        return SearchPlan(keywords=KEYWORDS)
    if schema is TopicLabels:
        ids = [int(i) for i in re.findall(r"cluster_id=(\d+)", user)]
        return TopicLabels(
            topics=[TopicLabel(cluster_id=i, name=f"Tópico {i}", description="d") for i in ids]
        )
    n = len(re.findall(r"^\[\d+\]", user, flags=re.MULTILINE))
    first = int(re.search(r"cluster_id=(\d+)", user).group(1))
    return Assignments(assignments=[Assignment(tweet_index=i, cluster_id=first) for i in range(n)])


class FakeModel:
    """Imita `with_structured_output(..., include_raw=True)` de un chat model."""

    def __init__(self, parsing_error=None):
        self.parsing_error = parsing_error

    def with_structured_output(self, schema, method, include_raw):
        assert method == "json_schema" and include_raw
        model = self

        class Runnable:
            def invoke(self, messages):
                user = messages[1][1]
                return {
                    "raw": AIMessage(content="", usage_metadata=USAGE),
                    "parsed": None if model.parsing_error else fake_response(schema, user),
                    "parsing_error": model.parsing_error,
                }

        return Runnable()


def fake_llm(settings, model="claude-haiku-5-5", parsing_error=None) -> LLM:
    llm = LLM(settings)  # settings con LLM_PROVIDER=none: no construye un modelo real
    llm.settings = settings.model_copy(update={"llm_provider": "anthropic", "llm_model": model})
    llm.enabled = True
    llm._model = FakeModel(parsing_error)
    return llm


def run(settings, sink, **kwargs):
    return runner.run_analysis(
        settings,
        theme="elecciones",
        n_topics=3,
        n_subtopics=2,
        depth=2,
        llm=kwargs.pop("llm", None) or fake_llm(settings),
        trace_sink=sink,
        **kwargs,
    )


def by_id(spans):
    return {s["id"]: s for s in spans}


def test_full_run_builds_a_connected_tree(settings):
    sink = MemorySink()
    result = run(settings, sink)
    spans, index = sink.spans, by_id(sink.spans)

    roots = [s for s in spans if s["parent_id"] is None]
    assert [s["name"] for s in roots] == ["run"]
    names = {s["name"] for s in spans}
    assert {"plan_queries", "retrieve", "search", "split_topic[raíz]", "fit.kmeans"} <= names
    assert {"llm.plan_keywords", "probe", "llm.refine_keywords"} <= names
    assert {"llm.label_topics", "llm.reassign"} <= names
    probe = next(s for s in spans if s["name"] == "probe")
    assert index[probe["parent_id"]]["name"] == "plan_queries"
    assert probe["output"]["n_tweets"] > 0 and probe["output"]["candidates"]

    # Cada llamada al LLM cuelga de un nodo del grafo, aunque LangGraph use otros hilos
    for s in spans:
        if s["kind"] == "llm":
            assert index[s["parent_id"]]["kind"] == "node"
    search = next(s for s in spans if s["name"] == "search")
    assert index[search["parent_id"]]["name"] == "retrieve"
    assert search["output"]["n_tweets"] == result.stats["n_tweets"]

    plan = next(s for s in spans if s["name"] == "plan_queries")
    assert "debate" in plan["output"]["keywords"]

    # Los totales de la corrida coinciden con la suma de los spans
    llm_spans = [s for s in spans if s["kind"] == "llm"]
    assert result.stats["llm_calls"] == len(llm_spans)
    assert result.stats["tokens_in"] == 1_000 * len(llm_spans)
    # Haiku 5.5: 1000 * 0.10/M + 100 * 0.50/M por llamada
    assert result.stats["cost_usd"] == pytest.approx(0.00015 * len(llm_spans))
    assert result.stats["status"] == "succeeded"
    summary = summarize_trace(spans)
    assert summary["cost_usd"] == pytest.approx(result.stats["cost_usd"])
    assert summary["status"] == "succeeded" and summary["errors"] == []


def test_prompts_are_truncated_by_default_and_full_with_flag(settings):
    sink = MemorySink()
    run(settings, sink)
    label = next(s for s in sink.spans if s["name"] == "llm.label_topics")
    assert "caracteres]" in label["input"]["user"]

    full_settings = settings.model_copy(update={"trace_full_prompts": True, "llm_cache": False})
    sink = MemorySink()
    run(full_settings, sink, llm=fake_llm(full_settings))
    label = next(s for s in sink.spans if s["name"] == "llm.label_topics")
    assert "caracteres]" not in label["input"]["user"]


def test_cache_hits_cost_nothing_and_report_the_saving(settings):
    run(settings, MemorySink())  # llena la caché
    sink = MemorySink()
    result = run(settings, sink)
    llm_spans = [s for s in sink.spans if s["kind"] == "llm"]
    assert llm_spans and all(s["cache_hit"] for s in llm_spans)
    assert result.stats["cost_usd"] == 0 and result.stats["llm_calls"] == 0
    assert summarize_trace(sink.spans)["saved_cost_usd"] > 0


def test_old_cache_entries_still_work(settings):
    llm = fake_llm(settings)
    key = llm._cache_key(SearchPlan, "s", "u")
    path = settings.cache_dir / "llm" / f"{key}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(SearchPlan(keywords=["viejo"]).model_dump_json(), encoding="utf-8")
    assert llm.structured(SearchPlan, "s", "u").keywords == ["viejo"]


def test_budget_degrades_instead_of_aborting(settings):
    tight = settings.model_copy(update={"max_cost_usd": 0.0002, "llm_cache": False})
    sink = MemorySink()
    result = run(tight, sink, llm=fake_llm(tight))
    events = [s["name"] for s in sink.spans if s["kind"] == "event"]
    assert "budget_exceeded" in events and "degraded" in events
    assert result.stats["status"] == "degraded"
    assert summarize_trace(sink.spans)["status"] == "degraded"
    assert result.topics  # la corrida terminó con nombres TF-IDF
    assert result.stats["cost_usd"] < 0.0002 + 0.00015  # a lo sumo una llamada de más


def test_reassign_cap_is_recorded(settings):
    capped = settings.model_copy(update={"max_llm_reassign": 2, "llm_cache": False})
    sink = MemorySink()
    run(capped, sink, llm=fake_llm(capped))
    cap = [s for s in sink.spans if s["name"] == "max_llm_reassign_reached"]
    assert cap and cap[0]["attributes"]["reviewed"] == 2
    assert cap[0]["attributes"]["skipped"] == cap[0]["attributes"]["candidates"] - 2


def test_invalid_llm_responses_degrade_instead_of_failing(settings):
    sink = MemorySink()
    bad = fake_llm(settings, parsing_error="JSON inválido")
    result = runner.run_analysis(
        settings.model_copy(update={"llm_cache": False}),
        theme="debate",  # sin LLM se busca solo con la temática: tiene que traer mensajes
        n_topics=3,
        depth=1,
        llm=bad,
        trace_sink=sink,
    )

    # Cada llamada inválida queda en error en la traza...
    failed = {s["name"] for s in sink.spans if s["status"] == "error"}
    assert {"llm.plan_keywords", "llm.label_topics"} <= failed
    assert "run" not in failed and "plan_queries" not in failed
    # ...y la corrida sigue sin LLM: keywords de la temática y nombres por términos TF-IDF
    steps = {s["attributes"].get("step") for s in sink.spans if s["name"] == "degraded"}
    assert {"plan_keywords", "label_topics"} <= steps
    assert result.stats["status"] == "degraded"
    assert result.keywords == ["debate"] and result.topics


def test_provider_rejections_are_retried(settings):
    from foco_social import llm as llm_module

    class Rejected(Exception):
        """Como el error de Groq: el código viene en el cuerpo de la respuesta."""

        def __init__(self, message):
            super().__init__(message)
            self.body = {"error": {"code": "json_validate_failed", "failed_generation": ""}}

    class Flaky:
        def __init__(self, failures):
            self.failures = failures
            self.calls = 0

        def invoke(self, messages):
            self.calls += 1
            if self.calls <= self.failures:
                raise Rejected("Failed to validate JSON")
            return "ok"

    flaky = Flaky(failures=llm_module.INVALID_RESPONSE_ATTEMPTS - 1)
    assert LLM._invoke(flaky, []) == "ok" and flaky.calls == llm_module.INVALID_RESPONSE_ATTEMPTS

    always = Flaky(failures=99)
    with pytest.raises(ValueError, match="Respuesta del LLM inválida"):
        LLM._invoke(always, [])
    assert always.calls == llm_module.INVALID_RESPONSE_ATTEMPTS

    # Otros errores (red, clave inválida) no se reintentan acá: se propagan tal cual
    class Other:
        def invoke(self, messages):
            raise RuntimeError("401")

    with pytest.raises(RuntimeError):
        LLM._invoke(Other(), [])


def test_no_results_leaves_a_failed_trace(settings):
    sink = MemorySink()
    with pytest.raises(ValueError, match="No se encontraron mensajes"):
        runner.run_analysis(settings, theme="nada", keywords=["zzzz-no-existe"], trace_sink=sink)
    summary = summarize_trace(sink.spans)
    assert summary["status"] == "failed"
    assert any(e["span"] == "retrieve" for e in summary["errors"])


def test_recursion_limit_is_recorded(settings, monkeypatch):
    monkeypatch.setattr(runner, "RECURSION_LIMIT", 2)
    sink = MemorySink()
    with pytest.raises(GraphRecursionError):
        runner.run_analysis(settings, theme="elecciones", keywords=KEYWORDS, trace_sink=sink)
    assert any(s["name"] == "recursion_limit_reached" for s in sink.spans)


def test_without_llm_the_trace_has_no_llm_spans_and_zero_cost(settings):
    sink = MemorySink()
    result = runner.run_analysis(
        settings, theme="elecciones", keywords=KEYWORDS, n_topics=3, trace_sink=sink
    )
    assert not [s for s in sink.spans if s["kind"] == "llm"]
    assert result.stats["cost_usd"] == 0 and result.stats["status"] == "succeeded"
    tree = render_tree(sink.spans)
    assert tree.splitlines()[0].startswith("◆ run") and "split_topic[raíz]" in tree


def test_cli_writes_trace_and_foco_trace_reads_it(sample_csv, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LLM_PROVIDER", "none")
    base = ["--theme", "elecciones", "--keywords", ",".join(KEYWORDS), "--data", str(sample_csv)]
    main(["run", *base, "--topics", "3"])
    [run_dir] = (tmp_path / "runs").iterdir()
    spans = [json.loads(line) for line in (run_dir / "trace.jsonl").read_text("utf-8").splitlines()]
    assert spans[-1]["name"] == "run" and spans[-1]["run_id"] == run_dir.name
    assert "costo: USD" in (run_dir / "report.md").read_text("utf-8")

    capsys.readouterr()
    main(["trace"])  # la última corrida
    out = capsys.readouterr().out
    assert "◆ run" in out and "split_topic[raíz]" in out and "Estado: succeeded" in out

    main(["trace", run_dir.name[-10:], "--kind", "retrieval"])
    assert "⌕ search" in capsys.readouterr().out

    main(["trace", str(run_dir), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["status"] == "succeeded" and len(payload["spans"]) == len(spans)


def test_sample_source_is_used_by_default(settings):
    # Sanity check del fixture: el dataset sintético tiene mensajes para estas keywords
    assert StaticSource(settings.data_path).search(KEYWORDS)
