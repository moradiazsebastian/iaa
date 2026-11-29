# Observabilidad: `observability.py` y `trace_view.py`

Cada corrida deja una **traza**: un registro de cada paso con su duración, qué cambió, y en
las llamadas al LLM los tokens, el costo y si la respuesta salió de caché.

## Ver una traza

```bash
foco run --theme "elecciones" ...     # escribe runs/<id>/trace.jsonl
foco trace                            # la última corrida
foco trace 20261128-2051              # por parte del nombre de la carpeta
foco trace runs/<id> --kind llm       # solo las llamadas al LLM
foco trace runs/<id> --json           # resumen y spans en JSON
```

```
◆ run  29.2 s  n_tweets=289, n_topics=9
├─ ■ retrieve  28 ms  tweets=0 → 289, queue=0 → 1, ...
│  └─ ⌕ search  27 ms  n_tweets=289, hit_limit=False
├─ ■ split_topic[raíz]  16.2 s  queue=1 → 3, topics_added=3, ...
│  ├─ ◎ fit.kmeans  115 ms  n_clusters=3, sizes=133, 97, 59, zero_confidence=0
│  ├─ ✦ llm.label_topics  8.3 s  1,158→189 tok  USD 0.0002
│  └─ ✦ llm.reassign  6.8 s  1,347→642 tok  USD 0.0005
...
Estado: succeeded · 29.21 s · 21 spans
LLM: 9 llamadas, 0 desde caché · 7,232 tokens de entrada, 2,067 de salida · USD 0.0021
```

`report.md` incluye también tokens, costo y estado de la corrida.

## Spans

| Tipo | Marca | Qué registra | Dónde se crea |
|---|---|---|---|
| `run` | ◆ | la corrida entera; su estado (`succeeded`, `degraded`, `failed`) | `runner.run_analysis` |
| `node` | ■ | un nodo del grafo y qué cambió en el estado (conteos, nunca contenido) | `traced()` en `graph/build.py` |
| `retrieval` | ⌕ | la búsqueda: keywords, fechas, límite, mensajes encontrados. El sondeo (`probe`) agrega las keywords sin resultados y los términos frecuentes | `Nodes.retrieve`, `plan_keywords` |
| `clustering` | ◎ | el método de tópicos: tamaño de cada grupo, mensajes con confianza 0 | `Nodes.split_topic` |
| `llm` | ✦ | tarea, prompts, respuesta, tokens, costo, acierto de caché | `LLM.structured` |
| `event` | • | algo que pasó en un instante (ver abajo) | varios |

Cada `split_topic` se nombra con el tópico que divide (`split_topic[2.1]`), porque el nodo
se repite muchas veces.

Campos de cada span: `id`, `parent_id`, `run_id`, `name`, `kind`, `started_at`, `ended_at`,
`duration_ms`, `status`, `error`, `input`, `output`, `tokens_in`, `tokens_out`, `cost_usd`,
`cache_hit` y `attributes`.

## Eventos

| Evento | Cuándo |
|---|---|
| `max_llm_reassign_reached` | había más mensajes dudosos que `MAX_LLM_REASSIGN`; dice cuántos quedaron sin revisar |
| `recursion_limit_reached` | el grafo superó su límite de pasos (`RECURSION_LIMIT` en `runner.py`) |
| `budget_exceeded` | se alcanzó `MAX_COST_USD` y se evitó una llamada al LLM |
| `degraded` | por falta de presupuesto, un paso usó su alternativa sin LLM |
| `not_split` | un tópico no se dividió (pocos mensajes o sin estructura) |
| `keywords_refined` | el LLM ajustó las keywords con el sondeo; dice cuáles agregó y cuáles quitó |
| `not_grounded` | el sondeo no trajo mensajes y quedaron las keywords de la primera lista |

Los errores no son eventos: el span donde ocurrió queda con `status: error` y el mensaje,
igual que todos sus padres hasta `run`.

## Costo y presupuesto

- El costo sale de los tokens que informa el proveedor por una tabla de precios en USD por
  millón de tokens (`DEFAULT_PRICES` en `observability.py`). **Los precios cambian**: se
  pisan con `LLM_PRICES` en `.env`, p. ej. `LLM_PRICES={"claude-opus-5-5": [4, 20]}`.
  Ollama cuesta 0. Un modelo sin precio deja el costo de la traza como incompleto.
- En un acierto de caché no se gasta nada; el span guarda en `saved_cost_usd` lo que habría
  costado. La caché del LLM guarda ahora también el uso de tokens; las entradas viejas se
  siguen leyendo, con ahorro 0.
- **`MAX_COST_USD`** pone un tope por corrida. Al alcanzarlo, la corrida no se corta: deja
  de llamar al LLM, nombra los tópicos con términos TF-IDF, conserva la asignación del
  clustering, y termina con estado `degraded`. Los aciertos de caché siguen permitidos.

## Prompts y privacidad

Los prompts contienen texto de tweets. Por defecto se guardan truncados a 500 caracteres;
con `TRACE_FULL_PROMPTS=true` se guardan completos (útil para depurar un prompt).

## Cómo funciona por dentro

- `Tracer` abre spans con `tracer.span(nombre, tipo)`. El span abierto viaja en un
  `contextvar`, así que cada span nuevo queda como hijo del anterior sin pasarlo por
  parámetro, también en los hilos que LangGraph usa para correr nodos.
- El código instrumentado usa `get_tracer()`. Sin tracer activo, devuelve uno que no hace
  nada: las funciones se pueden llamar igual fuera de una corrida (p. ej. el LLM-as-a-Judge
  del benchmark).
- `runner.run_analysis` crea el tracer y lo activa con `use_tracer()`. Siempre hay tracer,
  aunque no haya destino: así `stats` trae `tokens_in`, `tokens_out`, `cost_usd` y `status`
  también en la API.
- **Destinos** (`Sink`): `JsonlSink` (la CLI; escribe y vacía el buffer en cada span, así la
  traza sobrevive a una corrida que se corta), `MemorySink` (tests) y `NullSink`. La base de
  datos va a ser otro destino más.
- `trace_view.py` arma el árbol (`render_tree`) y los totales (`summarize_trace`) a partir
  de los spans, sin importar de dónde se leyeron.

## Para instrumentar algo nuevo

```python
from foco_social.observability import get_tracer

with get_tracer().span("mi_paso", "clustering", metodo="x") as span:
    span.set_input(n_textos=len(textos))      # resume: listas → largo, textos → truncados
    resultado = hacer_algo()
    span.set_output(n_grupos=len(resultado))
get_tracer().event("algo_paso", detalle=3)
```
