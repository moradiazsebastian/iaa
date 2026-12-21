# Foco Social

**Foco Social** analiza conversaciones de X (Twitter) y de datasets locales. El chat es la
entrada principal. También están disponibles Análisis rápido (legacy) y la CLI.

## Monitoreo desde el chat

1. Describí qué querés investigar. El chat puede pedirte datos antes de preparar un plan
   con consultas, fechas, límites y método de clasificación.
2. Revisá, editá o aprobá la propuesta vigente. [TwitterAPI.io](https://twitterapi.io/) cerró
   el 19/12/2026. Para analizar el dataset local, iniciá una sesión nueva sin configurar
   `TWITTERAPI_IO_API_KEY`. La búsqueda en X no cambia de fuente automáticamente.
3. Consultá los tópicos, la cobertura y el costo acumulado. Podés pedir cifras o ejemplos de
   una ronda, comparar rondas y seguir la etapa en curso desde el chat.
4. Aprobá por separado cada búsqueda adicional, división de tópicos, reclasificación o
   exploración con BERTopic Explorer. Las acciones de análisis reutilizan el corpus guardado
   y el historial permite volver a las rondas y versiones anteriores.

Cada búsqueda admite hasta 2000 mensajes de X o 5000 del dataset. En X se pueden configurar
hasta 100 solicitudes de descarga. La clasificación con IA procesa hasta 2000 mensajes en
lotes de 20. El plan muestra sus propios límites antes de la aprobación.

El chat usa LangGraph y LangChain con proveedores de LLM configurables. Prefiere BERTopic
para agrupar y propone KMeans cuando BERTopic no está disponible. Las subdivisiones pueden
usar BERTopic aunque el agrupamiento anterior se haya hecho con KMeans.

## Inicio rápido con la CLI

Requiere Python 3.10+.

```bash
git clone https://github.com/moradiazsebastian/iaa.git && cd iaa
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # Windows: copy .env.example .env
```

**Sin API key** (agrupamiento clásico + etiquetas por términos frecuentes):

```bash
foco run --theme "elecciones" --keywords debate,encuesta,fraude,voto,inflacion,candidato --provider none
```

**Con LLM**: completar `ANTHROPIC_API_KEY` en `.env` y:

```bash
foco run --theme "elecciones presidenciales"
```

Ambos usan el dataset sintético de `data/sample/` (ver [data/README.md](data/README.md)).

## Uso

```bash
foco run   --theme "<temática>" [opciones]   # análisis + reporte
foco eval  --theme "<temática>" [opciones]   # análisis + métricas contra etiquetas manuales
foco repro --theme "<temática>" [opciones]   # dos corridas sin caché: ¿cuánto difieren?
foco compare --theme "<temática>" [opciones] # cada método de tópicos, con y sin LLM
foco trace [corrida]                         # ejecución paso a paso: tiempos, tokens, costo
foco make-sample                             # regenera el dataset sintético
```

| opción | descripción |
|---|---|
| `--method kmeans\|lda\|bertopic` | método de detección de tópicos (pisa `TOPIC_MODEL`) |
| `--keywords a,b,c` | keywords de búsqueda; si se omite, las propone el LLM a partir de la temática |
| `--topics N` / `--subtopics N` | cantidad de tópicos / subtópicos por tópico (default: automática) |
| `--depth D` | 1 = solo tópicos, 2 = tópicos + subtópicos (default 2) |
| `--max-tweets N` | máximo de mensajes a recuperar (default 2000) |
| `--since` / `--until` | rango de fechas ISO, p. ej. `2026-10-01` |
| `--data PATH` | otro dataset (pisa `DATA_PATH`) |
| `--provider` / `--model` | pisan `LLM_PROVIDER` / `LLM_MODEL` |

Cada ejecución crea `runs/<fecha>-<tipo>-<tema>/` con:

- `report.md`: árbol de tópicos con proporciones, descripciones y mensajes de ejemplo
- `assignments.csv`: tópico asignado a cada mensaje
- `topics.json`, `config.json` (parámetros, keywords, configuración, tiempos, llamadas al LLM), `run.log`
- `eval.json` / `repro.json` según el comando

En Linux/macOS hay atajos en el `Makefile` (`make run THEME="..."`, `make test`, ...).

## Cómo funciona el análisis por CLI

```
START → plan_queries → retrieve → split_topic ⟲ (mientras queden tópicos por subdividir) → END
```

1. **plan_queries**: el LLM expande la temática en keywords (sinónimos, hashtags, nombres propios).
2. **retrieve**: busca en la fuente de datos (DuckDB sobre CSV/Parquet), priorizando mensajes con más interacción.
3. **split_topic**: para el conjunto de mensajes en la cabeza de la cola:
   - agrupa los mensajes con el método elegido (ver abajo);
   - el LLM **nombra y describe** cada grupo a partir de una muestra (la mitad, los de más
     interacción; la otra mitad, al azar);
   - el LLM **reclasifica solo los mensajes ambiguos** (los que quedan casi a la misma distancia
     de dos centroides);
   - si no se llegó a la profundidad pedida, cada tópico vuelve a la cola para buscar subtópicos.

Para nombrar tópicos, el LLM recibe muestras. La reasignación de mensajes ambiguos tiene un
tope configurable. En el chat, la clasificación por mensaje aplica sus propios límites.

### Métodos de detección de tópicos

Se eligen con `TOPIC_MODEL` o `--method`. Los pasos del LLM son los mismos para los tres.

| Método | Cómo agrupa | Instalación |
|---|---|---|
| `kmeans` (default) | TF-IDF (o embeddings) + KMeans | incluido |
| `lda` | Latent Dirichlet Allocation sobre conteo de palabras. Rinde peor en textos cortos | incluido |
| `bertopic` | embeddings multilingües → UMAP → HDBSCAN. Los tópicos finos que encuentra se unen jerárquicamente en tópicos de nivel 1 y quedan como subtópicos. Los mensajes que no encajan en ningún tópico (outliers) van al tópico más cercano y son los primeros que revisa el LLM | `pip install -e ".[bertopic]"` (~2 GB) |

`foco compare` corre la grilla método × (con / sin LLM) con las mismas keywords y los mismos
mensajes, y guarda una tabla en `runs/<id>/results.md`. Ejemplo sin LLM sobre el dataset
sintético (`--topics 4 --subtopics 2`):

| método | ARI tópicos | ARI subtópicos | segundos |
|---|---|---|---|
| kmeans | 0.22 | 0.26 | 0.3 |
| lda | 0.16 | 0.21 | 1.6 |
| bertopic | 0.27 | 0.36 | 18 |

El dataset sintético es chico y artificial: la comparación que importa es sobre los datos
etiquetados reales.

### BERTopic Explorer

[BERTopic Explorer](https://github.com/fcalabrow/skill-bertopic), de Facundo Calabró,
es la skill del repositorio para explorar un corpus local sin partir de una consulta.
Puede tomar una muestra aleatoria, limpiar los tweets y guardar un resumen de los
tópicos con ejemplos. Desde el chat podés pedir «Explorá otros temas en la primera ronda».
El agente propone una muestra para aprobar y el worker ejecuta la skill sobre los mensajes guardados.

La skill es un submódulo fijado a una revisión. Para probarla desde la raíz del
repositorio, usá Python 3.11 o superior y `uv`. `uv` prepara un entorno propio con
las dependencias del script. La primera ejecución descarga el modelo de embeddings.

```bash
git submodule update --init -- .agents/skills/bertopic-explorer
uv run --script .agents/skills/bertopic-explorer/scripts/topic_modeling.py run --input data/sample/tweets.csv --text-col text --id-col id --sample 200 --out-dir runs/bertopic-explorer
```

El resumen queda en `runs/bertopic-explorer/topics_summary.json` y las asignaciones en
`runs/bertopic-explorer/clusters.parquet`. Para consultar ejemplos de un tópico, usá
el subcomando `inspect` de la skill con ese archivo.

### Fuentes de datos

Todas implementan `TweetSource.search(keywords, since, until, limit)` (`src/foco_social/sources/`):

- `StaticSource`: dataset estático; también expone `sql()` de solo lectura.
- `ReplaySource`: simula tiempo real reproduciendo el dataset por timestamp (`advance()` mueve el reloj).
- `TwitterApiSource`: integración de X con TwitterAPI.io. [Cómo se registra el cierre](docs/sources.md).

## Evaluación

- `foco eval` compara contra las columnas `topic` / `subtopic` del dataset:
  **ARI** y **NMI** (acuerdo entre particiones, sin importar los nombres) y **matched_accuracy**
  (emparejando 1 a 1 tópicos predichos y reales con el algoritmo húngaro).
- `foco repro` corre dos veces **sin caché** y reporta el ARI entre ambas corridas. Es la métrica
  para el umbral de tolerancia de reproducibilidad.

Referencia sin LLM sobre el dataset sintético (`--topics 4 --subtopics 2`): ARI de tópicos ≈ 0.22,
matched_accuracy ≈ 0.59. El LLM debería superar esta línea de base.

## Configuración (`.env`)

| variable | default | |
|---|---|---|
| `LLM_PROVIDER` | `anthropic` | `anthropic`, `openai`, `google_genai`, `groq`, `ollama` o `none` |
| `LLM_MODEL` | `claude-opus-5-5` | cualquier modelo del proveedor elegido |
| `LLM_EFFORT` | `low` | esfuerzo de razonamiento (solo Anthropic) |
| `LLM_CACHE` | `true` | caché en disco de respuestas del LLM (`.cache/`) |
| `DATA_PATH` | `data/sample/tweets.csv` | |
| `TWITTERAPI_IO_API_KEY` | sin configurar | selecciona TwitterAPI.io (servicio cerrado) |
| `MONITORING_MAX_COST_USD` | sin límite | presupuesto acumulado de las sesiones nuevas |
| `TOPIC_MODEL` | `kmeans` | `kmeans`, `lda` o `bertopic` |
| `EMBEDDINGS` | `tfidf` | solo para `kmeans`; `sentence-transformers` requiere `pip install -e ".[embeddings]"` |
| `SUBTOPIC_MODEL` | automático | permite fijar el método de subdivisión por separado |
| `MAX_LLM_REASSIGN` | `1000` | máximo de mensajes dudosos u outliers que reclasifica el LLM por nivel |
| `DATABASE_URL` / `POSTGRES_URL` | sin configurar | conexión para sesiones, historial y corridas de la app |
| `ANALYSIS_WORKER_ENABLED` | `false` | habilita las capacidades de análisis del worker en la API |
| `SEED` | `42` | |
| `LANGSMITH_TRACING` | `false` | opcional: trazas en LangSmith con `LANGSMITH_API_KEY` |

Para Groq (modelos abiertos por API, con plan gratuito): `LLM_PROVIDER=groq`,
`LLM_MODEL=openai/gpt-oss-120b` y `GROQ_API_KEY`. La app web usa los proveedores configurados en la API.

Para usar el proveedor que ya tenés, configurá `LLM_PROVIDER`, `LLM_MODEL` y una sola clave:
`OPENAI_API_KEY` para `openai`, `ANTHROPIC_API_KEY` para `anthropic`, o `GOOGLE_API_KEY`
(también `GEMINI_API_KEY`) para `google_genai`. Gemini requiere instalar el extra
`pip install -e ".[google]"`. La CLI y la API local leen la configuración desde el entorno
o desde `.env` en la raíz del repo.

`LLM_TASKS` permite seleccionar otro modelo o proveedor para una etapa sin cambiar el resto
de la corrida. Ver [configuración por etapa](docs/llm.md#modelos-por-etapa).

### Modelo local con Ollama

`.env` no se sube al repo, así que cada integrante puede usar su propio proveedor sin
afectar a los demás.

```bash
pip install -e ".[ollama]"
ollama pull qwen2.5:7b
```

En tu `.env`:

```
LLM_PROVIDER=ollama
LLM_MODEL=qwen2.5:7b
```

O para una sola corrida, sin tocar `.env`: `foco run --theme "..." --provider ollama --model qwen2.5:7b`.

Con Ollama se usan temperatura 0 y la semilla `SEED`. `LLM_NUM_CTX` (default 16384) amplía la
ventana de contexto, porque la de Ollama por defecto es demasiado chica para los prompts de etiquetado.
`LLM_BASE_URL` sirve si el servidor corre en otro puerto u otra máquina. Usá un modelo que
soporte salida estructurada (JSON schema), como `qwen2.5`, `llama3.1` o `mistral-nemo`.

**Reproducibilidad.** Los modelos de Claude actuales no aceptan `temperature`, así que no se
puede fijar en 0. Las corridas se hacen repetibles con semillas fijas en el clustering y el
muestreo, y con la caché del LLM: la misma consulta devuelve la misma respuesta guardada.
Si se cambia un prompt o el modelo, la clave de la caché cambia y se vuelve a llamar a la API.

## App web

El **Chat** abre en `/`, **Historial** en `/historial` y **Análisis rápido (legacy)** en `/analisis`.
Cada sesión guardada tiene un enlace en `/monitoreo/{id}`. El historial reúne tus sesiones y
las corridas de análisis rápido.

En producción, Vercel sirve Next.js con assistant-ui y la API FastAPI. Supabase guarda sesiones,
corridas y trazas. Con el worker de Cloud Run habilitado, la API descarga y clasifica los
mensajes, el worker agrupa el corpus guardado y la API retoma el nombrado y la revisión.
El worker también ejecuta BERTopic Explorer y las corridas en segundo plano de Análisis rápido.
[Operación del worker](docs/worker.md)

Para ejecutar la app completa en local, seguí la instalación de Python de arriba, prepará
Node.js 22 y pnpm y configurá `DATABASE_URL`. Para una prueba local podés usar
`sqlite:///./foco.sqlite3`. Luego aplicá las migraciones y arrancá ambos servicios.

```bash
foco db upgrade
uvicorn foco_social.api:app --reload --port 8000   # terminal 1, desde la raíz
# terminal 2, desde la raíz
cd web
pnpm install
pnpm dev
```

La web queda en `http://localhost:3000`. Ver [configuración local, endpoints y despliegue](docs/web.md).

## Estructura

Ver [docs/](docs/README.md) para una explicación de cada archivo.

```
src/foco_social/
  cli.py            comandos foco run | eval | repro | compare | make-sample
  api.py            API HTTP (FastAPI) para la app web
  monitoring*.py    orquestación, acciones y resumen de las sesiones del chat
  runner.py         ejecuta el grafo y guarda resultados
  config.py         configuración (.env)
  llm.py            LLM vía LangChain + salida estructurada + caché
  prompts.py        prompts del agente
  schemas.py        modelos de datos y esquemas de salida del LLM
  clustering.py     vectorización + KMeans
  observability.py  trazas de cada corrida (spans, costo, presupuesto)
  db/               persistencia y migraciones: sesiones, corridas y trazas
  trace_view.py     árbol y resumen de una traza (foco trace)
  topic_models.py   métodos de tópicos intercambiables (KMeans, LDA, BERTopic)
  graph/            estado, nodos y armado del grafo LangGraph
  sources/          fuentes de datos (estática, replay, TwitterAPI.io)
  evaluation/       métricas y generador de datos sintéticos
tests/              tests sin red (el LLM se simula)
web/                app Next.js con assistant-ui y pruebas de frontend
data/sample/        dataset sintético de ejemplo
api/index.py        entrypoint de Vercel (solo importa la API)
vercel.json         configuración de Vercel
```

## Desarrollo

Ver [instrucciones para agentes](AGENTS.md), [flujo de contribución](CONTRIBUTING.md) y [pendientes](docs/roadmap.md). Mantené el README y las instrucciones actualizados con cada cambio.

```bash
pytest -q
ruff check src tests api
ruff format --check src tests api
```

La CI (GitHub Actions) corre lint, tests y una evaluación completa sin LLM. No necesita secretos.
