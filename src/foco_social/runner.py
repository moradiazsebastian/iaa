"""Ejecuta el agente de punta a punta y guarda los resultados en runs/<id>/."""

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pandas as pd
from langgraph.errors import GraphRecursionError

from foco_social.config import Settings
from foco_social.graph import build_graph
from foco_social.llm import LLM, validate_analysis_llm
from foco_social.observability import Sink, Tracer, use_tracer
from foco_social.schemas import KeywordPlan, Topic
from foco_social.sources import StaticSource, TweetSource
from foco_social.topic_models import TopicFit

log = logging.getLogger(__name__)

RECURSION_LIMIT = 2000  # pasos máximos del grafo; cada split_topic cuenta uno


@dataclass
class AnalysisResult:
    params: dict
    keywords: list[str]
    topics: list[Topic]
    assignments: dict[str, str]  # tweet_id -> path del tópico más específico
    texts: dict[str, str]
    stats: dict = field(default_factory=dict)
    keyword_plan: KeywordPlan | None = None

    def topic_names(self) -> dict[str, str]:
        return {t.path: t.name for t in self.topics}

    def assignments_frame(self) -> pd.DataFrame:
        names = self.topic_names()
        rows = []
        for tweet_id, path in self.assignments.items():
            level1 = path.split(".")[0] if path else ""
            rows.append(
                {
                    "id": tweet_id,
                    "topic_path": path,
                    "topic": names.get(level1, "(sin tópico)"),
                    "subtopic": names.get(path, "") if "." in path else "",
                    "text": self.texts[tweet_id],
                }
            )
        return pd.DataFrame(rows)


def run_analysis(
    settings: Settings,
    theme: str,
    keywords: list[str] | None = None,
    n_topics: int | None = None,
    n_subtopics: int | None = None,
    depth: int = 2,
    max_tweets: int = 2000,
    since: datetime | None = None,
    until: datetime | None = None,
    source: TweetSource | None = None,
    llm: LLM | None = None,
    run_id: str | None = None,
    trace_sink: Sink | None = None,
    prepared_fit: TopicFit | None = None,
) -> AnalysisResult:
    """Ejecuta el agente. Cada paso queda en la traza que recibe `trace_sink`; sin destino,
    la traza no se guarda pero las estadísticas incluyen igual tokens y costo.

    Si la corrida falla, la traza queda escrita hasta el paso que falló y la excepción se
    propaga. El destino lo cierra quien lo creó.
    """
    source = source or StaticSource(settings.data_path)
    if llm is None:
        validate_analysis_llm(settings, keywords)
        llm = LLM(settings)
    graph = build_graph(source, llm, settings, prepared_fit=prepared_fit)
    tracer = Tracer(
        run_id or uuid.uuid4().hex,
        trace_sink,
        prices=settings.llm_prices,
        full_prompts=settings.trace_full_prompts,
        max_cost_usd=settings.max_cost_usd,
    )

    params = {
        "theme": theme,
        "keywords": keywords or [],
        "n_topics": n_topics,
        "n_subtopics": n_subtopics,
        "depth": depth,
        "max_tweets": max_tweets,
        "since": since,
        "until": until,
    }
    started = time.perf_counter()
    with (
        use_tracer(tracer),
        tracer.span(
            "run",
            "run",
            method=settings.topic_model,
            provider=settings.llm_provider,
            model=settings.llm_model if llm.enabled else None,
        ) as root,
    ):
        root.set_input(theme=theme, keywords=", ".join(keywords or []), depth=depth)
        try:
            state = graph.invoke(params, config={"recursion_limit": RECURSION_LIMIT})
        except GraphRecursionError:
            tracer.event("recursion_limit_reached", limit=RECURSION_LIMIT)
            raise
        # degraded: por presupuesto o por respuestas inválidas, algún paso siguió sin el LLM
        status = "degraded" if tracer.budget_exceeded or tracer.degraded else "succeeded"
        root.set_attributes(status=status)
        root.set_output(n_tweets=len(state["tweets"]), n_topics=len(state["topics"]))
    elapsed = time.perf_counter() - started

    return AnalysisResult(
        params={**params, "since": str(since or ""), "until": str(until or "")},
        keywords=state["keywords"],
        topics=sorted(state["topics"], key=lambda t: [int(p) for p in t.path.split(".")]),
        assignments=state["assignments"],
        texts={i: t.text for i, t in state["tweets"].items()},
        keyword_plan=state.get("keyword_plan"),
        stats={
            "run_id": tracer.run_id,
            "status": status,
            "seconds": round(elapsed, 1),
            "n_tweets": len(state["tweets"]),
            "llm_calls": llm.calls,
            "llm_cache_hits": llm.cache_hits,
            "tokens_in": tracer.total_tokens_in,
            "tokens_out": tracer.total_tokens_out,
            "cost_usd": round(tracer.total_cost_usd, 6),
        },
    )


def save_run(result: AnalysisResult, settings: Settings, run_dir: Path) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    config = {
        "params": result.params,
        "keywords": result.keywords,
        "keyword_plan": result.keyword_plan.model_dump() if result.keyword_plan else None,
        "stats": result.stats,
        "settings": settings.model_dump(
            mode="json",
            include={
                "llm_provider",
                "llm_model",
                "llm_tasks",
                "llm_effort",
                "llm_cache",
                "llm_num_ctx",
                "data_path",
                "topic_model",
                "embeddings",
                "embedding_model",
                "max_llm_reassign",
                "keyword_grounding",
                "seed",
                "trace_full_prompts",
                "max_cost_usd",
                "llm_prices",
                "runs_dir",
                "cache_dir",
            },
        ),
    }
    (run_dir / "config.json").write_text(json.dumps(config, indent=2, ensure_ascii=False), "utf-8")
    (run_dir / "topics.json").write_text(
        json.dumps([t.model_dump() for t in result.topics], indent=2, ensure_ascii=False), "utf-8"
    )
    result.assignments_frame().to_csv(run_dir / "assignments.csv", index=False, encoding="utf-8")
    (run_dir / "report.md").write_text(render_report(result), "utf-8")
    return run_dir


def render_report(result: AnalysisResult) -> str:
    lines = [
        f"# Tópicos: {result.params['theme']}",
        "",
        f"- Mensajes analizados: {result.stats['n_tweets']}",
        (
            f"- Tiempo: {result.stats['seconds']} s · llamadas al LLM: {result.stats['llm_calls']}"
            f" (caché: {result.stats['llm_cache_hits']})"
        ),
        (
            f"- Tokens: {result.stats.get('tokens_in', 0):,} de entrada, "
            f"{result.stats.get('tokens_out', 0):,} de salida · "
            f"costo: USD {result.stats.get('cost_usd', 0):.4f} · "
            f"estado: {result.stats.get('status', 'succeeded')}"
        ),
        "- Ejecución paso a paso: `foco trace` sobre esta carpeta",
        "",
    ]
    if result.keyword_plan:
        lines += render_keyword_plan(result.keyword_plan) + [""]
    else:
        lines += [f"Keywords: {', '.join(result.keywords)}", ""]
    lines += ["## Tópicos", ""]
    for t in result.topics:
        indent = "  " * (t.level - 1)
        lines.append(
            f"{indent}- **{t.path} {t.name}** — {t.n_tweets} mensajes "
            f"({t.share_of_total:.0%} del total, {t.share_of_parent:.0%} del nivel superior)"
        )
        lines.append(f"{indent}  {t.description}")
        for tweet_id in t.sample_tweet_ids:
            text = " ".join(result.texts[tweet_id].split())
            lines.append(f"{indent}  > {text}")
    return "\n".join(lines) + "\n"


SOURCE_LABELS = {
    "user": "escritas por el usuario",
    "theme": "solo la temática (sin LLM)",
    "llm": "propuestas por el LLM",
    "grounded": "propuestas por el LLM y ajustadas con un sondeo de los datos",
}


def render_keyword_plan(plan: KeywordPlan) -> list[str]:
    """Sección del reporte: de dónde salieron las keywords y cuáles trajeron mensajes."""

    def counted(keywords: list[str], counts: dict[str, int]) -> str:
        return ", ".join(f"{k} ({counts[k]})" if k in counts else k for k in keywords)

    lines = ["## Keywords", "", f"- Origen: {SOURCE_LABELS[plan.source]}"]
    if plan.hits:
        found = [k for k in plan.final if plan.hits.get(k)]
        lines.append(
            f"- Con resultados (mensajes recuperados con cada una): {counted(found, plan.hits)}"
        )
        empty = [k for k in plan.final if plan.hits.get(k) == 0]
        if empty:
            lines.append(f"- **Sin resultados:** {', '.join(empty)}")
    else:
        lines.append(f"- Búsqueda: {', '.join(plan.final)}")
    if plan.source in ("llm", "grounded") and plan.n_probe is not None:
        lines.append(
            f"- Primera lista del LLM (mensajes en un sondeo de {plan.n_probe}): "
            + counted(plan.proposed, plan.probe_hits)
        )
    if plan.discarded:
        reasons = [
            f"{k} (sin resultados)" if plan.probe_hits.get(k) == 0 else f"{k} (la quitó el LLM)"
            for k in plan.discarded
        ]
        lines.append(f"- Descartadas: {', '.join(reasons)}")
    if plan.added:
        lines.append(f"- Agregadas a partir de los datos: {', '.join(plan.added)}")
    return lines
