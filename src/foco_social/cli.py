"""Línea de comandos: foco run | eval | repro | compare | benchmark | prepare-boca | make-sample."""

import argparse
import json
import logging
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

from foco_social.config import Settings, get_settings
from foco_social.evaluation.metrics import compare, evaluate, level
from foco_social.graph.nodes import plan_keywords
from foco_social.llm import LLM, LLMConfigurationError
from foco_social.observability import JsonlSink, read_jsonl
from foco_social.runner import AnalysisResult, run_analysis, save_run
from foco_social.sources import StaticSource
from foco_social.trace_view import render_summary, render_tree, summarize_trace

log = logging.getLogger("foco_social")
METHODS = ["kmeans", "lda", "bertopic"]
TRACE_FILE = "trace.jsonl"


def main(argv: list[str] | None = None) -> None:
    load_dotenv()  # exporta .env al entorno (API keys, LANGSMITH_*)
    parser = _build_parser()
    args = parser.parse_args(argv)
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        args.func(args)
    except LLMConfigurationError as e:
        sys.exit(str(e))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="foco", description="Detección de tópicos con LLMs")
    sub = parser.add_subparsers(required=True)

    analysis = argparse.ArgumentParser(add_help=False)
    analysis.add_argument("--theme", required=True, help="Temática a analizar")
    analysis.add_argument(
        "--keywords", help="Keywords separadas por coma (si no, las propone el LLM)"
    )
    analysis.add_argument("--topics", type=int, help="Cantidad de tópicos (default: automática)")
    analysis.add_argument(
        "--subtopics", type=int, help="Subtópicos por tópico (default: automática)"
    )
    analysis.add_argument("--depth", type=int, default=2, help="1 = tópicos, 2 = + subtópicos")
    analysis.add_argument("--max-tweets", type=int, default=2000)
    analysis.add_argument("--since", type=datetime.fromisoformat)
    analysis.add_argument("--until", type=datetime.fromisoformat)
    analysis.add_argument("--data", type=Path, help="Dataset (pisa DATA_PATH)")
    analysis.add_argument("--provider", help="Proveedor de LLM (pisa LLM_PROVIDER)")
    analysis.add_argument("--model", help="Modelo (pisa LLM_MODEL)")
    analysis.add_argument("--embedding-model", help="Modelo de embeddings (pisa EMBEDDING_MODEL)")

    single = argparse.ArgumentParser(add_help=False)
    single.add_argument("--method", choices=METHODS, help="Método de tópicos (pisa TOPIC_MODEL)")

    p = sub.add_parser(
        "run", parents=[analysis, single], help="Ejecuta el análisis y guarda el reporte"
    )
    p.set_defaults(func=cmd_run)

    p = sub.add_parser(
        "eval", parents=[analysis, single], help="Ejecuta y compara contra etiquetas manuales"
    )
    p.set_defaults(func=cmd_eval)

    p = sub.add_parser(
        "repro", parents=[analysis, single], help="Ejecuta dos veces sin caché y compara"
    )
    p.set_defaults(func=cmd_repro)

    p = sub.add_parser(
        "compare",
        parents=[analysis],
        help="Evalúa cada método de tópicos con y sin LLM, sobre los mismos mensajes",
    )
    p.add_argument("--methods", default=",".join(METHODS), help="Métodos separados por coma")
    p.add_argument(
        "--llm", choices=["both", "on", "off"], default="both", help="Con LLM, sin LLM o ambos"
    )
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser(
        "benchmark",
        parents=[analysis, single],
        help="Ejecuta las suites de benchmark (relevancia y modelos de embeddings en BERTopic)",
    )
    p.add_argument(
        "--embedding-models",
        default="tfidf,paraphrase-multilingual-MiniLM-L12-v2",
        help="Modelos de embeddings separados por coma (usar 'tfidf' como baseline léxico)",
    )
    p.set_defaults(func=cmd_benchmark)

    p = sub.add_parser(
        "prepare-boca",
        help="Normaliza y genera el dataset etiquetado (Ground Truth) de partidos de Boca",
    )
    p.add_argument(
        "--boca-root",
        type=Path,
        default=Path("../tp/Datasets/Boca"),
        help="Carpeta raíz con los partidos crudos de Boca",
    )
    p.add_argument(
        "--out-dir",
        type=Path,
        default=Path("data/benchmark"),
        help="Carpeta destino para los CSVs etiquetados",
    )
    p.set_defaults(func=cmd_prepare_boca)

    p = sub.add_parser("trace", help="Muestra la ejecución paso a paso de una corrida")
    p.add_argument(
        "run",
        nargs="?",
        default="last",
        help="Carpeta de la corrida, su trace.jsonl, parte de su nombre, o 'last' (default)",
    )
    p.add_argument("--kind", help="Solo estos tipos de span, separados por coma (p. ej. llm)")
    p.add_argument("--json", action="store_true", help="Resumen y spans en JSON")
    p.set_defaults(func=cmd_trace)

    p = sub.add_parser("db", help="Migraciones de la base de datos (usa DATABASE_URL)")
    p.add_argument("action", choices=["upgrade", "current", "revision"])
    p.add_argument("-m", "--message", help="Descripción de la migración nueva (para 'revision')")
    p.set_defaults(func=cmd_db)

    p = sub.add_parser("make-sample", help="Genera el dataset sintético de ejemplo")
    p.add_argument("--out", type=Path, default=Path("data/sample/tweets.csv"))
    p.add_argument("--per-subtopic", type=int, default=40)
    p.add_argument("--seed", type=int, default=42)
    p.set_defaults(func=cmd_make_sample)
    return parser


# --- Comandos -------------------------------------------------------------------


def cmd_run(args) -> None:
    settings = _settings(args)
    run_dir = _start_run(settings, args.theme, "run")
    result = _analyze(args, settings, run_dir)
    save_run(result, settings, run_dir)
    print((run_dir / "report.md").read_text(encoding="utf-8"))
    print(f"Resultados en {run_dir}")


def cmd_eval(args) -> None:
    settings = _settings(args)
    gold = StaticSource(settings.data_path).labels()
    if gold is None:
        sys.exit("El dataset no tiene columna 'topic': no hay etiquetas para evaluar.")
    run_dir = _start_run(settings, args.theme, "eval")
    result = _analyze(args, settings, run_dir)
    save_run(result, settings, run_dir)
    metrics = _evaluate(result, gold, args.depth)
    (run_dir / "eval.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False), "utf-8")
    print(json.dumps(metrics, indent=2, ensure_ascii=False))
    print(f"Resultados en {run_dir}")


def cmd_repro(args) -> None:
    settings = _settings(args, llm_cache=False)
    run_dir = _start_run(settings, args.theme, "repro")
    runs = []
    for i in (1, 2):
        log.info("Corrida %d de 2", i)
        result = _analyze(args, settings, run_dir / f"run{i}")
        save_run(result, settings, run_dir / f"run{i}")
        runs.append(result.assignments_frame().set_index("id")["topic_path"])

    metrics = {
        "topics": compare(level(runs[0], 1), level(runs[1], 1)),
        "full": compare(runs[0], runs[1]),
        "same_tweets": set(runs[0].index) == set(runs[1].index),
    }
    (run_dir / "repro.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False), "utf-8")
    print(json.dumps(metrics, indent=2, ensure_ascii=False))
    print(f"Resultados en {run_dir}")


def cmd_compare(args) -> None:
    """Grilla método × (con / sin LLM). Todas las celdas usan las mismas keywords y mensajes."""
    base = _settings(args)
    gold = StaticSource(base.data_path).labels()
    if gold is None:
        sys.exit("El dataset no tiene columna 'topic': no hay etiquetas para evaluar.")
    methods = [m.strip() for m in args.methods.split(",") if m.strip()]
    unknown = set(methods) - set(METHODS)
    if unknown:
        sys.exit(f"Métodos desconocidos: {', '.join(sorted(unknown))}")
    llm_modes = {"both": [False, True], "on": [True], "off": [False]}[args.llm]
    if True in llm_modes and base.llm_provider == "none":
        sys.exit("--llm on/both requiere un proveedor de LLM (LLM_PROVIDER o --provider)")

    run_dir = _start_run(base, args.theme, "compare")
    keywords = (
        [k.strip() for k in args.keywords.split(",")]
        if args.keywords
        else plan_keywords(
            args.theme,
            LLM(base),
            source=StaticSource(base.data_path),
            since=args.since,
            until=args.until,
            grounded=base.keyword_grounding,
        ).final
    )
    log.info("Keywords compartidas por todas las celdas: %s", keywords)

    rows = []
    for method in methods:
        for use_llm in llm_modes:
            cell = f"{method}-{'llm' if use_llm else 'sin-llm'}"
            log.info("=== %s ===", cell)
            settings = base.model_copy(
                update={
                    "topic_model": method,
                    "llm_provider": base.llm_provider if use_llm else "none",
                }
            )
            row = {"método": method, "llm": settings.llm_model if use_llm else "-"}
            try:
                result = _analyze(args, settings, run_dir / cell, keywords=keywords)
            except ImportError as e:
                log.warning("%s omitido: %s", cell, e)
                rows.append({**row, "error": str(e)})
                continue
            save_run(result, settings, run_dir / cell)
            metrics = _evaluate(result, gold, args.depth)
            (run_dir / cell / "eval.json").write_text(
                json.dumps(metrics, indent=2, ensure_ascii=False), "utf-8"
            )
            row.update(
                {
                    "mensajes": result.stats["n_tweets"],
                    "tópicos": sum(t.level == 1 for t in result.topics),
                    "ARI": metrics["topics"]["ari"],
                    "NMI": metrics["topics"]["nmi"],
                    "acc": metrics["topics"]["matched_accuracy"],
                }
            )
            if "subtopics" in metrics:
                row.update(
                    {
                        "ARI sub": metrics["subtopics"]["ari"],
                        "NMI sub": metrics["subtopics"]["nmi"],
                        "acc sub": metrics["subtopics"]["matched_accuracy"],
                    }
                )
            row.update(
                {
                    "segundos": result.stats["seconds"],
                    "llamadas LLM": result.stats["llm_calls"],
                    "costo USD": result.stats["cost_usd"],
                }
            )
            rows.append(row)

    table = pd.DataFrame(rows)
    table.to_csv(run_dir / "results.csv", index=False, encoding="utf-8")
    markdown = _markdown_table(table)
    (run_dir / "results.md").write_text(
        f"# Comparación: {args.theme}\n\nKeywords: {', '.join(keywords)}\n\n{markdown}\n", "utf-8"
    )
    print(markdown)
    print(f"Resultados en {run_dir}")


def cmd_benchmark(args) -> None:
    """Ejecuta las suites del Benchmark (Suite A: Relevancia, Suite B: Modelos de Embeddings)."""
    from foco_social.evaluation.benchmark import (
        benchmark_embeddings,
        benchmark_relevance_filters,
    )

    settings = _settings(args)
    run_dir = _start_run(settings, args.theme, "benchmark")
    df = pd.read_csv(settings.data_path)
    keywords = (
        [k.strip() for k in args.keywords.split(",")]
        if args.keywords
        else [k.strip() for k in args.theme.split(",") if k.strip()]
    )

    sections = [f"# Benchmark: {args.theme}", f"- Dataset: `{settings.data_path}`", ""]

    if "is_relevant" in df.columns:
        rel_table = benchmark_relevance_filters(df, args.theme, keywords)
        rel_table.to_csv(run_dir / "relevance_results.csv", index=False, encoding="utf-8")
        rel_md = _markdown_table(rel_table)
        sections += ["## Suite A: Clasificación de Relevancia y Filtrado de Ruido", "", rel_md, ""]

    emb_models = [m.strip() for m in args.embedding_models.split(",") if m.strip()]
    emb_table = benchmark_embeddings(
        df,
        models=emb_models,
        n_topics=args.topics,
        n_subtopics=args.subtopics,
        depth=args.depth,
        topic_model=settings.topic_model,
        settings=settings,
    )
    emb_table.to_csv(run_dir / "embedding_results.csv", index=False, encoding="utf-8")
    emb_md = _markdown_table(emb_table)
    sections += ["## Suite B: Modelos de Embeddings y Calidad de Partición", "", emb_md, ""]

    report_text = "\n".join(sections)
    (run_dir / "benchmark_report.md").write_text(report_text, encoding="utf-8")
    print(report_text)
    print(f"Resultados en {run_dir}")


def cmd_prepare_boca(args) -> None:
    from foco_social.evaluation.boca import build_boca_benchmark

    paths = build_boca_benchmark(args.boca_root, args.out_dir)
    summary = json.loads(paths["summary"].read_text(encoding="utf-8"))
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"Datasets de benchmark generados en {args.out_dir}")


def cmd_trace(args) -> None:
    path = _find_trace(args.run, get_settings().runs_dir)
    spans = read_jsonl(path)
    if not spans:
        sys.exit(f"La traza {path} está vacía.")
    summary = summarize_trace(spans)
    if args.json:
        print(json.dumps({"summary": summary, "spans": spans}, indent=2, ensure_ascii=False))
        return
    kinds = {k.strip() for k in args.kind.split(",")} if args.kind else None
    print(f"Traza: {path}\n")
    print(render_tree(spans, kinds))
    print()
    print(render_summary(summary))


def _find_trace(run: str, runs_dir: Path) -> Path:
    """Resuelve el argumento de `foco trace` a un archivo trace.jsonl."""
    candidate = Path(run)
    if candidate.is_file():
        return candidate
    if (candidate / TRACE_FILE).is_file():
        return candidate / TRACE_FILE
    traces = sorted(runs_dir.rglob(TRACE_FILE), key=lambda p: p.stat().st_mtime, reverse=True)
    if run != "last":
        traces = [p for p in traces if run in str(p.parent.relative_to(runs_dir))]
    if not traces:
        sys.exit(f"No encontré trazas para '{run}' en {runs_dir}/")
    return traces[0]


def cmd_db(args) -> None:
    from foco_social.db import migrate

    url = get_settings().database_url
    if not url:
        sys.exit("Falta DATABASE_URL (o POSTGRES_URL) en el entorno o en .env.")
    if args.action == "upgrade":
        migrate.upgrade(url)
        print("Base de datos actualizada a la última migración.")
    elif args.action == "current":
        migrate.current(url)
    else:
        if not args.message:
            sys.exit("Indicá qué cambia con -m 'descripción'.")
        migrate.new_revision(url, args.message)


def cmd_make_sample(args) -> None:
    from foco_social.evaluation.synthetic import generate

    df = generate(per_subtopic=args.per_subtopic, seed=args.seed)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(args.out, index=False, encoding="utf-8")
    print(f"{len(df)} mensajes guardados en {args.out}")


# --- Auxiliares -----------------------------------------------------------------


def _settings(args, **overrides) -> Settings:
    return get_settings(
        data_path=args.data,
        llm_provider=args.provider,
        llm_model=args.model,
        topic_model=getattr(args, "method", None),
        embedding_model=getattr(args, "embedding_model", None),
        **overrides,
    )


def _analyze(
    args, settings: Settings, run_dir: Path, keywords: list[str] | None = None
) -> AnalysisResult:
    """Corre el agente y escribe su traza en `run_dir/trace.jsonl`."""
    if keywords is None and args.keywords:
        keywords = [k.strip() for k in args.keywords.split(",")]
    sink = JsonlSink(run_dir / TRACE_FILE)
    try:
        return run_analysis(
            settings,
            theme=args.theme,
            keywords=keywords,
            n_topics=args.topics,
            n_subtopics=args.subtopics,
            depth=args.depth,
            max_tweets=args.max_tweets,
            since=args.since,
            until=args.until,
            run_id=run_dir.name,
            trace_sink=sink,
        )
    finally:
        sink.close()


def _evaluate(result: AnalysisResult, gold: pd.DataFrame, depth: int) -> dict:
    """Métricas de tópicos (y subtópicos si corresponde) contra las etiquetas manuales."""
    pred = result.assignments_frame().set_index("id")["topic_path"]
    return evaluate(pred, gold, depth, result.topic_names())


def _markdown_table(df: pd.DataFrame) -> str:
    df = df.fillna("")
    lines = ["| " + " | ".join(df.columns) + " |", "|" + "---|" * len(df.columns)]
    lines += ["| " + " | ".join(str(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join(lines)


def _start_run(settings: Settings, theme: str, kind: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", theme.lower()).strip("-")[:40]
    run_dir = settings.runs_dir / f"{datetime.now():%Y%m%d-%H%M%S}-{kind}-{slug}"
    run_dir.mkdir(parents=True, exist_ok=True)
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    logging.basicConfig(level=logging.WARNING, format=fmt)
    log.setLevel(logging.INFO)
    handler = logging.FileHandler(run_dir / "run.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter(fmt))
    log.addHandler(handler)
    log.info(
        "Run %s · método=%s proveedor=%s modelo=%s",
        run_dir.name,
        settings.topic_model,
        settings.llm_provider,
        settings.llm_model,
    )
    return run_dir


if __name__ == "__main__":
    main()
