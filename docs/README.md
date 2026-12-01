# Documentación del código

Guía de qué hace cada archivo Python del proyecto. Para instalar y ejecutar, ver el
[README principal](../README.md). Hacia dónde va el proyecto: [roadmap.md](roadmap.md). Pruebas realizadas y sus
resultados: [bitacora.md](bitacora.md).

## Recorrido de una ejecución

```
foco run --theme "..."                         cli.py
   └─ run_analysis()                           runner.py
        ├─ Settings (.env)                     config.py
        ├─ StaticSource (datos)                sources/
        ├─ LLM (LangChain + caché)             llm.py, prompts.py, schemas.py
        └─ grafo LangGraph                     graph/
             plan_queries → retrieve → split_topic ⟲
                             búsqueda y agrupamiento          analysis_tools.py
                                          └─ fit_topics        topic_models.py
   └─ save_run() → runs/<id>/
foco eval / repro / compare → métricas         evaluation/metrics.py
```

## Índice

| Archivo | Qué hace | Doc |
|---|---|---|
| `cli.py` | Comandos `foco run`, `eval`, `repro`, `compare` y `make-sample` | [cli.md](cli.md) |
| `runner.py` | Ejecuta el grafo de punta a punta y guarda los resultados | [runner.md](runner.md) |
| `api.py`, `api/index.py`, `vercel.json` | API HTTP para la app web y su despliegue en Vercel | [web.md](web.md) |
| `monitoring*.py` | Sesiones, aprobaciones, autorrevisión, acciones y resumen del chat | [web.md](web.md#sesiones-de-monitoreo) |
| `db/` | Base de datos de la app web: corridas, tópicos, asignaciones y trazas | [database.md](database.md) |
| `worker.py` | Cola durable y ejecución fuera de la API | [worker.md](worker.md) |
| `auth.py`, `web/src/proxy.ts`, `web/src/app/login/` | Login con Google (Supabase) solo para el equipo | [auth.md](auth.md) |
| `config.py` | Configuración leída de `.env` | [config.md](config.md) |
| `llm.py` | Acceso al LLM con salida estructurada y caché en disco | [llm.md](llm.md) |
| `observability.py`, `trace_view.py` | Trazas paso a paso, costo, presupuesto y `foco trace` | [observability.md](observability.md) |
| `prompts.py` | Textos de los prompts | [prompts.md](prompts.md) |
| `schemas.py` | Modelos de datos y esquemas de respuesta del LLM | [schemas.md](schemas.md) |
| `topic_models.py` | Métodos de tópicos intercambiables: KMeans, LDA, BERTopic | [topic_models.md](topic_models.md) |
| `clustering.py` | Vectorización (TF-IDF / embeddings) y KMeans | [clustering.md](clustering.md) |
| `analysis_tools.py` | Búsqueda de tweets y división de un corpus en un nivel de tópicos | [graph.md](graph.md#uso-directo-de-las-herramientas) |
| `graph/state.py`, `graph/nodes.py`, `graph/build.py` | El agente en LangGraph | [graph.md](graph.md) |
| `sources/` | Dataset estático, reproducción y búsqueda en X mediante TwitterAPI.io | [sources.md](sources.md) · [búsqueda en X](web.md#búsqueda-en-vivo-en-x) |
| `evaluation/metrics.py`, `evaluation/synthetic.py` | Métricas y dataset sintético | [evaluation.md](evaluation.md) |
| `tests/*.py` | Tests automáticos | [tests.md](tests.md) |

Todo el código está en `src/foco_social/`. Los `__init__.py` solo exponen los nombres
públicos de cada paquete (por ejemplo `from foco_social.sources import StaticSource`).

## ¿Dónde toco si quiero...?

| Quiero... | Archivo |
|---|---|
| mejorar las keywords, los nombres de tópicos o la reasignación | `prompts.py` |
| agregar un paso al agente | `graph/nodes.py` + `graph/build.py` |
| usar otro método de tópicos | `TOPIC_MODEL` en `.env`, o `--method` |
| agregar un método de tópicos | `topic_models.py` |
| comparar métodos | `foco compare` |
| ajustar TwitterAPI.io o agregar otra fuente | `sources/twitterapi.py` o una nueva clase en `sources/` |
| agregar una métrica | `evaluation/metrics.py` + `cmd_eval` en `cli.py` |
| agregar una opción de configuración | `config.py` + `.env.example` |
| agregar un comando | `cli.py` |
