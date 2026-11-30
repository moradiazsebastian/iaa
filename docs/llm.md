# `llm.py`: acceso al LLM

Clase `LLM`: la única puerta de entrada al modelo de lenguaje. El resto del código no sabe
qué proveedor se usa.

## Construcción (`_build`)

Usa `init_chat_model()` de LangChain con `LLM_PROVIDER` y `LLM_MODEL`, más ajustes por
proveedor:

| Proveedor | Ajustes |
|---|---|
| `anthropic` | `max_tokens=16000` y `effort` (de `LLM_EFFORT`). **No** se pasa `temperature`, porque los modelos de Claude actuales la rechazan |
| `ollama` | `temperature=0`, `seed=SEED`, `num_ctx=LLM_NUM_CTX` y un tope de 2048 tokens de salida (`num_predict`), para que un modelo chico no genere sin fin |
| `openai` | API de OpenAI con `OPENAI_API_KEY` |
| `google_genai` | Gemini Developer API con `GOOGLE_API_KEY` (alternativa: `GEMINI_API_KEY`). Requiere el extra `.[google]` |
| `groq` | cliente de OpenAI con la URL de Groq y `GROQ_API_KEY`. La salida estructurada usa **modo estricto** (`strict: true`): el modelo solo puede generar JSON que cumpla el esquema. `reasoning_effort` sale de `LLM_EFFORT` (por defecto `low`) y la salida tiene un tope de 4096 tokens: gpt-oss razona antes de responder, y con el tope por defecto el razonamiento se comía los tokens y el JSON quedaba cortado. 6 reintentos ante el límite por minuto (429) |
| proveedor general | `base_url` si `LLM_BASE_URL` está definido |

**Respuestas inválidas.** Si el proveedor rechaza la respuesta (Groq: `json_validate_failed`) o
el modelo agota los tokens sin cerrar el JSON (`LengthFinishReasonError`), `structured` reintenta
hasta 3 veces y después lanza `ValueError`. Los nodos no cortan la corrida por eso: las keywords
quedan en la temática, los tópicos se nombran con términos TF-IDF y el lote de reasignación
conserva la asignación del clustering. Cada caso deja un evento `degraded` en la traza y la
corrida termina con estado `degraded`.

## Modelos por etapa

`LLM_PROVIDER` y `LLM_MODEL` definen el modelo general. `LLM_TASKS` es un objeto JSON
opcional con excepciones para `plan_keywords`, `refine_keywords`, `label_topics`
y `reassign`. Por ejemplo, con Gemini como modelo general y Anthropic para los nombres:

```dotenv
LLM_PROVIDER=google_genai
LLM_MODEL=<id de un modelo de Gemini>
GOOGLE_API_KEY=<clave de Google AI Studio>
ANTHROPIC_API_KEY=<clave de Anthropic>
LLM_TASKS={"label_topics":{"provider":"anthropic","model":"claude-haiku-5-5"}}
```

Dentro del proveedor general basta indicar `model`. Si cambia el proveedor, el modelo
es obligatorio y se usa el endpoint de ese proveedor. `LLM_BASE_URL` aplica solo al
proveedor general. El selector web y `--model` cambian el modelo general. Con
`--provider none` o `use_llm=false` se desactivan todas las llamadas. Los perfiles
`orchestrate` y `classify_tweets` están reservados para el flujo de monitoreo.

Cada llamada registra su proveedor y modelo efectivos. En `LLM_PRICES` se puede
usar una clave `proveedor:modelo` para distinguir precios del mismo modelo por
proveedor. Las claves por modelo siguen funcionando. El presupuesto considera el
total estimado de la corrida, con las llamadas sin precio identificadas en la traza.

Con `LLM_PROVIDER=none` no se crea ningún modelo, y `enabled` es `False`. Los nodos del
grafo revisan `llm.enabled` y usan alternativas sin LLM.

## `structured(schema, system, user) -> instancia de schema`

El único método que usan los nodos. Recibe una clase Pydantic de `schemas.py`, el prompt de
sistema y el mensaje del usuario, y devuelve una instancia validada de esa clase.

Internamente usa `with_structured_output(schema, method="json_schema")`: el proveedor
restringe la respuesta al esquema JSON. Con Claude no hace falta forzar una llamada a una
herramienta, algo que los modelos nuevos no permiten.

## Caché en disco

Antes de llamar al modelo, calcula una clave SHA-256 con proveedor, modelo, effort,
esquema, prompt de sistema, mensaje y endpoint personalizado (si existe). Si existe `.cache/llm/<clave>.json`, devuelve esa
respuesta sin llamar a la API.

- **Por qué existe:** Claude no acepta `temperature=0`, así que dos llamadas iguales pueden
  responder distinto. La caché hace que re-ejecutar sobre los mismos datos dé el mismo
  resultado, y además ahorra costo y tiempo.
- **Cuándo se invalida:** si cambia cualquier parte de la clave (por ejemplo, se edita un
  prompt o se cambia de modelo), la clave es otra y se vuelve a llamar.
- **Cómo desactivarla:** `LLM_CACHE=false`, o borrar `.cache/`. `foco repro` la desactiva
  sola para medir la variación real.

## Trazas

Cada llamada abre un span de tipo `llm` (ver [observability.md](observability.md)) con la
tarea (`structured(..., task="label_topics")`), los prompts, la respuesta, los tokens que
informa el proveedor y el costo. Para leer los tokens se pide la respuesta con
`include_raw=True`; con esa opción, una respuesta que no respeta el esquema no lanza error
sola, así que `structured` lo lanza (`ValueError`).

La caché guarda la respuesta y su uso de tokens (marca `_foco_cache_v2`); las entradas
anteriores, que solo tienen la respuesta, se siguen leyendo.

Si la corrida superó `MAX_COST_USD`, `structured` lanza `BudgetExceeded` en vez de llamar al
modelo, y los nodos usan su alternativa sin LLM.

## Contadores

`calls` (llamadas reales a la API) y `cache_hits` (respuestas tomadas de la caché). Aparecen
en `config.json` y en el reporte.
