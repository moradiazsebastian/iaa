import contextvars
import json
import threading

import pytest

from foco_social.config import Settings
from foco_social.observability import (
    JsonlSink,
    MemorySink,
    Tracer,
    get_tracer,
    read_jsonl,
    summarize,
    truncate,
    use_tracer,
)


def make_tracer(**kwargs) -> tuple[Tracer, MemorySink]:
    sink = MemorySink()
    return Tracer("run-1", sink, **kwargs), sink


def test_nested_spans_record_parent_and_emit_children_first():
    tracer, sink = make_tracer()
    with (
        tracer.span("run", "run") as root,
        tracer.span("retrieve", "node") as node,
        tracer.span("search", "retrieval"),
    ):
        pass
    names = [s["name"] for s in sink.spans]
    assert names == ["search", "retrieve", "run"]
    by_name = {s["name"]: s for s in sink.spans}
    assert by_name["run"]["parent_id"] is None
    assert by_name["retrieve"]["parent_id"] == root.id
    assert by_name["search"]["parent_id"] == node.id
    assert all(s["run_id"] == "run-1" and s["duration_ms"] >= 0 for s in sink.spans)


def test_error_marks_span_and_propagates():
    tracer, sink = make_tracer()
    with pytest.raises(ValueError), tracer.span("split_topic[1]", "node"):
        raise ValueError("sin mensajes")
    assert sink.spans[0]["status"] == "error"
    assert sink.spans[0]["error"] == "ValueError: sin mensajes"
    assert tracer.current_span() is None  # el contexto se restauró


def test_event_is_child_of_current_span():
    tracer, sink = make_tracer()
    with tracer.span("split_topic[1]", "node") as node:
        tracer.event("max_llm_reassign_reached", reviewed=120, skipped=35)
    event = sink.spans[0]
    assert event["kind"] == "event" and event["parent_id"] == node.id
    assert event["attributes"] == {"reviewed": 120, "skipped": 35}


def test_usage_cost_and_budget():
    tracer, _ = make_tracer(max_cost_usd=0.05)
    with tracer.span("label", "llm") as span:
        tracer.record_usage(span, "anthropic", "claude-opus-5-5", 10_000, 1_000)
    # 10k * $4/M + 1k * $20/M = 0.04 + 0.02
    assert span.cost_usd == pytest.approx(0.06)
    assert tracer.total_cost_usd == pytest.approx(0.06)
    assert tracer.total_tokens_in == 10_000 and tracer.total_tokens_out == 1_000
    assert tracer.budget_exceeded


def test_cache_hit_costs_nothing_but_records_saving():
    tracer, _ = make_tracer()
    with tracer.span("label", "llm") as span:
        tracer.record_usage(span, "anthropic", "claude-haiku-5-5", 1_000_000, 0, cache_hit=True)
    assert span.cache_hit and span.cost_usd == 0.0
    assert span.attributes["saved_cost_usd"] == pytest.approx(0.10)
    assert tracer.total_cost_usd == 0.0


def test_local_models_are_free_and_unknown_models_have_no_price():
    tracer, _ = make_tracer(prices={"mi-modelo": (1.0, 2.0)})
    assert tracer.cost("ollama", "qwen2.5:7b", 5000, 5000) == 0.0
    assert tracer.cost("openai", "modelo-sin-precio", 5000, 5000) is None
    assert tracer.cost("openai", "mi-modelo", 1_000_000, 1_000_000) == pytest.approx(3.0)


def test_prompts_are_truncated_unless_full_prompts():
    long = "x" * 2000
    short_tracer, _ = make_tracer()
    full_tracer, _ = make_tracer(full_prompts=True)
    assert len(short_tracer.prompt(long)) < 600 and "[+1500 caracteres]" in short_tracer.prompt(
        long
    )
    assert full_tracer.prompt(long) == long


def test_summarize_never_stores_whole_collections():
    assert summarize({"a": 1, "b": 2}) == {"type": "dict", "len": 2}
    assert summarize(["t1", "t2", "t3"]) == {"type": "list", "len": 3}
    assert summarize(3) == 3 and summarize(None) is None
    assert truncate("corto") == "corto"


def test_get_tracer_is_a_no_op_without_active_tracer():
    tracer = get_tracer()
    assert not tracer.enabled
    with tracer.span("x", "node") as span:  # no falla ni escribe nada
        tracer.event("y")
    assert span.name == "x"


def test_use_tracer_activates_and_restores():
    tracer, sink = make_tracer()
    with use_tracer(tracer):
        assert get_tracer() is tracer
        with get_tracer().span("a", "node"):
            pass
    assert not get_tracer().enabled
    assert len(sink.spans) == 1


def test_context_propagates_to_threads_that_copy_the_context():
    tracer, sink = make_tracer()
    with use_tracer(tracer), tracer.span("split_topic", "node") as node:
        ctx = contextvars.copy_context()
        worker = threading.Thread(target=ctx.run, args=(_open_child,))
        worker.start()
        worker.join()
    child = next(s for s in sink.spans if s["name"] == "llm-en-hilo")
    assert child["parent_id"] == node.id


def _open_child():
    with get_tracer().span("llm-en-hilo", "llm"):
        pass


def test_jsonl_sink_writes_one_span_per_line(tmp_path):
    path = tmp_path / "runs" / "r1" / "trace.jsonl"
    sink = JsonlSink(path)
    tracer = Tracer("r1", sink)
    with tracer.span("run", "run"), tracer.span("retrieve", "node"):
        pass
    # Visible en disco antes de cerrar: sobrevive a una corrida interrumpida
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2
    tracer.close()
    with path.open("a", encoding="utf-8") as f:
        f.write('{"cortado": ')  # última línea a medio escribir
    spans = read_jsonl(path)
    assert [s["name"] for s in spans] == ["retrieve", "run"]
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[0])["kind"] == "node"


def test_settings_accept_prices_from_env(monkeypatch):
    monkeypatch.setenv("LLM_PRICES", '{"llama-3.3-70b": [0.6, 0.6]}')
    monkeypatch.setenv("MAX_COST_USD", "0.5")
    s = Settings(_env_file=None)
    assert s.llm_prices == {"llama-3.3-70b": (0.6, 0.6)}
    assert s.max_cost_usd == 0.5 and s.trace_full_prompts is False
