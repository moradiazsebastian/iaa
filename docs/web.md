# App web (Vercel)

La app web es una capa encima del agente: una API en Python que envuelve `run_analysis()` y
una interfaz en Next.js. La CLI sigue funcionando igual: nada de lo de abajo la afecta.

```
iaa/
├── src/foco_social/api.py   API (FastAPI): la usa la web, la CLI no
├── api/index.py             entrypoint de la API en Vercel; solo importa la API
├── web/                     interfaz en Next.js 16 (pnpm)
│   ├── src/app/             layout, página y estilos
│   ├── src/components/      formulario, resultados, árbol de temas, tabla, métricas
│   └── src/lib/             cliente de la API (api.ts), tipos y formatos
└── vercel.json              dos servicios: "web" (web/) y "api" (Python); /api/* va a la API
```

## Correr la app completa en local

Hacen falta dos terminales: la API en el puerto 8000 y la web en el 3000.

```bash
# Terminal 1: API (desde la raíz del repo)
pip install -e ".[dev]"
# Para el chat y el historial, configurá DATABASE_URL en el entorno o en .env.
# Ejemplo local: DATABASE_URL=sqlite:///./foco.sqlite3
foco db upgrade
uvicorn foco_social.api:app --reload --port 8000

# Terminal 2: web
cd web
corepack enable            # una vez; o usar "npx pnpm@10.34.3" en lugar de "pnpm"
pnpm install
pnpm dev
```

Abrir http://localhost:3000. En desarrollo, Next.js reenvía `/api/*` a
`http://127.0.0.1:8000` (`web/next.config.ts`), así que no hace falta configurar CORS.
La documentación interactiva de la API está en http://localhost:8000/docs.

La API usa la misma configuración que la CLI (`.env`): proveedor de LLM, dataset y método por
defecto. Para apuntar la web a una API en otro dominio, definir `NEXT_PUBLIC_API_BASE_URL` y
agregar ese origen a `CORS_ORIGINS` en la API.

Antes de abrir un pull request que toque `web/`: `pnpm lint && pnpm test && pnpm build`. La CI lo corre
(`.github/workflows/web.yml`) solo cuando cambia algo en `web/`.

## Endpoints

### Sesiones de monitoreo

El chat separa planificación, aprobación y ejecución. Requiere una base actualizada
con `foco db upgrade` y abre en `/`. Usa TwitterAPI.io si hay una clave configurada y
el dataset local de `DATA_PATH` en caso contrario.
Describí la situación y revisá el plan en la conversación para editar, aprobar o rechazar.
El **Historial** combina tus sesiones y los análisis rápidos del equipo en orden cronológico.
También se puede probar desde `/docs`.

| Pedido | Qué hace |
|---|---|
| `POST /api/sessions` | Crea una sesión. Enviá `{"use_llm": false}` para probar sin clave. |
| `POST /api/sessions/{id}/messages` | Recibe `{"content": "Quiero monitorear el debate", "keywords": ["debate"]}`. `keywords` es opcional. Con IA y sin keywords, el perfil `orchestrate` arma la propuesta sin consultar el dataset. |
| `GET /api/sessions/{id}` | Devuelve el estado, `execution_step` mientras hay una etapa en curso, mensajes, propuesta, decisiones y resultados. Con login, solo el dueño puede ver su sesión. |
| `POST /api/sessions/{id}/turns` | Agrega un turno al chat. Recibe el UUID del mensaje, `proposal_id`, `content` y la zona horaria opcional `time_zone`. |
| `POST /api/sessions/{id}/decisions` | Recibe `proposal_id` y `action` (`approve`, `edit`, `reject`). Para `edit` enviá también el `scope` completo. La edición genera otro ID; hay que aprobar esa propuesta. |
| `POST /api/sessions/{id}/next-search` | Prepara la búsqueda sugerida. Conserva la ronda anterior con su recomendación y requiere otra aprobación. |
| `POST /api/sessions/{id}/analysis-actions` | Prepara una división de tópico o reclasificación de mensajes guardados para aprobar por separado. |
| `GET /api/history` | Lista paginada de sesiones propias y análisis rápidos. `mine=true` limita también los análisis rápidos a los propios cuando hay login. |

La propuesta muestra términos, fechas, dataset, máximo de tweets (hasta 5000 en dataset),
modelos de análisis y cantidad máxima de llamadas lógicas al LLM. El presupuesto
opcional `MAX_COST_USD` conserva la semántica estimada de las corridas actuales.
El agrupamiento inicial usa KMeans con cantidad automática de tópicos. Una búsqueda completa sin
coincidencias se registra como `completed` con `result.stats.status = "no_matches"`.
Si TwitterAPI.io informa un error y no hay mensajes analizables, la sesión registra `source_error`.
Ante el cierre permanente (`410` con `service_discontinued`), la revisión no propone repetir la búsqueda.
Si se conservan resultados, el chat indica que la cobertura es parcial. Las etiquetas del plan de X
reflejan las alternativas compiladas y la sugerencia de otra búsqueda queda junto a su resultado.
Mientras el agente trabaja, el indicador de etapa aparece como último mensaje de Foco Social,
justo arriba de la caja de texto. Se retira cuando la ejecución termina o falla.

En **Editar plan**, se puede elegir el clasificador de los mensajes:

- **Reglas locales** extraen menciones y hashtags, y marcan relevancia aproximada.
- **Modelo con salida estructurada** usa la etapa `classify_tweets`. Se puede apuntar a un
  modelo liviano del proveedor existente, por ejemplo Claude Haiku, GPT-OSS 20B en Groq
  o un modelo local con JSON Schema en Ollama.
- **API Decisions** está disponible si la etapa apunta al endpoint oficial de OpenAI o Google.
  Usa `gpt-6-luna` o `gemini-decision-1`, respectivamente, con la clave de ese proveedor.
  Estas llamadas usan sus modelos dedicados aunque `LLM_TASKS` indique otro modelo
  para la opción de salida estructurada.

Un plan nuevo propone primero **API Decisions** cuando la ruta oficial y su clave están
configuradas. Si esa opción no está disponible, propone **Modelo con salida estructurada**
si la etapa tiene un modelo configurado, o **Reglas locales** en los demás casos.
La selección se muestra antes de aprobar y puede cambiarse en **Editar plan**.

También podés corregir el plan por escrito o preguntar por el resultado. Por ejemplo,
«Buscá desde las 22» prepara una versión nueva que vuelve a quedar pendiente.
Una confirmación inequívoca como «Aprobado», «Ejecutá el plan» u «Ok, prosigamos» aprueba
la versión vigente usando la misma decisión que el botón. Si el mensaje pide cambios,
la versión revisada vuelve a quedar pendiente.
La API guarda los mensajes con la sesión y descarta aprobaciones para versiones anteriores.

Después de una búsqueda, el mismo orquestador revisa la cobertura, la relevancia, los tópicos
y el aporte de rondas anteriores. Puede recomendar cerrar, reformular las consultas, cubrir otro
tramo o dividir un tópico. Las recomendaciones no inician descargas. Si falla la autorrevisión,
los resultados se conservan y la búsqueda en vivo puede usar sus reglas de seguimiento.

La división de tópicos y la reclasificación de los mensajes guardados tienen sus propias
propuestas de aprobación. Pueden proponerse desde el chat o mediante
`POST /api/sessions/{session_id}/analysis-actions`, y se resuelven con el ID de esa propuesta
en `/decisions`. El widget muestra los mensajes involucrados, las llamadas previstas y una
estimación de IA cuando el modelo tiene precio. Estas acciones no descargan nuevos mensajes.
El número de subtemas se elige a partir del corpus y solo se publica una nueva versión si hay
grupos suficientemente distintos. El selector de versiones permite volver a consultar el
agrupamiento anterior.

El resumen de sesión compara mensajes únicos, nuevos y relevantes por ronda, títulos de tópicos
y brechas de cobertura registradas. También separa el costo estimado de X del costo observado de
IA, incluidos los turnos de planificación, la autorrevisión y las acciones adicionales. Podés
configurar `MONITORING_MAX_COST_USD` como límite de cada sesión nueva o enviar `max_cost_usd`
al crear una sesión por API para usar un límite menor. La descarga reserva su máximo estimado
antes de empezar. El costo del LLM se conoce al responder, por lo que el límite se comprueba
entre llamadas. Si hay consumo sin precio, el subtotal visible es parcial y la sesión limitada
pausa las acciones con costo cuando el saldo no se puede calcular.

Los dos modos con IA revisan hasta 2000 mensajes por piloto, 20 por lote. El plan permite
especificar un aspecto para estimar sentimiento. Si la respuesta es inválida, se agota el
presupuesto o falla una llamada a Decisions, se conservan las etiquetas locales de ese lote.
El agrupamiento excluye mensajes marcados como irrelevantes y conserva los dudosos.
El resultado muestra el total recuperado, los incluidos y los
conteos de coincidencias por palabra clave antes y después del filtro.

### Búsqueda en vivo en X

Cargá `TWITTERAPI_IO_API_KEY` en el `.env` de la raíz del repositorio y recargá la página.
El chat usa X cuando hay una clave configurada. Para usarlo directamente desde la API,
enviá `"source": "twitterapi"` al crear la sesión o con el primer mensaje.

El plan muestra las consultas exactas de Advanced Search en modo `Latest`, las fechas,
el máximo de tweets únicos y el presupuesto estimado de la descarga. El respaldo inicial
conserva 80 tweets; el techo editable es de 2000. Las cinco solicitudes
predeterminadas cuestan hasta unos USD 0,015 con páginas de 20 tweets y la tarifa publicada.
Podés pedir otro límite por chat o en **Editar plan**. Se admiten de 1 a 100 solicitudes por
piloto. El cambio genera un plan pendiente con el costo y el tiempo recalculados.
El orquestador usa la hora actual en la zona del
navegador para interpretar fechas relativas y justificar el período elegido. Para un
evento puntual prioriza unas horas alrededor del evento, o el día local si solo se conoce
la fecha. Si el evento es reciente y no se puede fechar, propone una ventana reciente en
horas. Los siete días quedan como valor de respaldo para monitoreo general o sin IA.
Los períodos más largos se muestrean en ventanas de un día.

Al armar el primer plan, el chat puede explorar una página de X si el mensaje indica
un evento reciente e identifica una cuenta, un hashtag, un nombre compuesto o una sigla.
La exploración usa una ventana corta y una solicitud como máximo, sin reintentos ni
aprobación. Su costo estimado se incluye en el presupuesto de la sesión y se muestra
por separado en el resumen. Los hashtags repetidos orientan las consultas del plan.
La descarga para el análisis sigue sujeta a aprobación. Configurá
`MONITORING_X_EXPLORATION=false` para desactivar la exploración.

Para los planes en vivo con IA, el orquestador propone alternativas combinando términos
que pueden aparecer separados o en distinto orden. Reservá comillas para frases exactas.
En **Editar plan**, escribí una alternativa por línea. Si el piloto incluye menos de
12 mensajes y hay términos de ampliación, la revisión puede proponer otra consulta en
la misma ventana. Cada variante muestra sus tweets únicos y relevantes y cuánto agregó
respecto de los pilotos anteriores de esa sesión.

El backend espacia las solicitudes por proceso y respeta `Retry-After` ante un 429.
Cuenta los reintentos dentro del límite aprobado y usa un presupuesto de descarga inicial de 60 s,
con seis segundos adicionales por cada solicitud por encima de cinco.
Con 100 solicitudes, el techo de descarga llega a 630 s. El proyecto conserva
`services.api.functions["api/index.py"].maxDuration=300` en `vercel.json`; una petición
puede agotarlo antes del techo de descarga. Con Fluid Compute, Hobby permite hasta 300 s;
Pro/Enterprise permiten hasta 800 s y hasta 1800 s por función en la beta de duración
extendida con runtimes compatibles. Para Python, esos valores se fijan por entrypoint
en `vercel.json` y requieren otro despliegue. El valor predeterminado del proyecto se
configura en Settings → Functions → Advanced Settings → Function Max Duration.
Ver [configuración oficial de duración](https://vercel.com/docs/functions/configuring-functions/duration).

Los prompts y las propuestas iniciales de respaldo se conservan: 100 mensajes del
dataset, 80 en X y cinco solicitudes si no se pide otro valor. `max_llm_calls` se
calcula según el plan; no es una cuota fija independiente. El editor usa la metadata
`max_tweet_limit`, `max_classified` y `classification_batch_size` publicada por la API.
Los planes guardados conservan su alcance hasta editar y aprobar otra propuesta.

El texto del asistente, incluidas respuestas en streaming, revisiones y explicaciones,
se renderiza con Markdown/GFM: párrafos, listas, tablas, citas, enlaces y bloques de código.
El HTML embebido no se ejecuta y las imágenes remotas se muestran como texto alternativo.
Las subdivisiones conservan su flujo de propuesta y aprobación y reutilizan los mensajes
guardados. Prefieren BERTopic local si el método raíz es KMeans y no hay una elección
explícita en `SUBTOPIC_MODEL`; si falta el modelo o la dependencia, el respaldo a KMeans
se registra en la ejecución. Ver [métodos de tópicos](topic_models.md).
`TWITTERAPI_IO_MIN_REQUEST_INTERVAL_S` vale 5,1 s por defecto. Con créditos cargados
se puede configurar en 0,1 s para permitir hasta 10 solicitudes por segundo por proceso.

El resultado indica cuántos tweets devolvió el proveedor, duplicados, costo estimado y
motivo de finalización. Desde el resultado vigente podés preparar una reclasificación
de los mensajes guardados. **Resumen de la sesión**, en el encabezado, se abre al pasar
el puntero o al activar el botón, y muestra el aporte y el costo de cada ronda.

Si la revisión propone otra búsqueda, escribí «Prepará la búsqueda sugerida» o pedila
con tus palabras en una sesión con IA. El agente muestra el nuevo plan y explica cómo
seguir. Cada descarga requiere aprobar la propuesta correspondiente.

El chat pide `Accept: text/event-stream` al enviar mensajes, turnos y decisiones.
SSE entrega fragmentos de texto visible (`text_delta`), la confirmación de guardado
(`final`) o un error de la operación (`error`). Después del cierre, la interfaz
recupera el estado de la sesión. Los clientes JSON pueden seguir usando los mismos
endpoints. Si se corta la conexión, la interfaz consulta la sesión y conserva el ID
del turno para un eventual reintento. Cuando hay un tope explícito de gasto, el chat
usa el texto validado que ya produjo el orquestador, sin otra llamada de narración.
La explicación del primer plan usa la fuente, el límite y las fechas de la propuesta validada.
Se guarda en `initial_plan_explanation` y aparece en una entrada anterior al widget de búsqueda.
Los tópicos nuevos se nombran en español aunque el corpus esté en otro idioma.

El chat envía un UUID en `POST /api/sessions/{id}/messages`. El orquestador puede
responder, pedir una aclaración o devolver el primer plan. Los turnos previos se
guardan en `opening_turns` y el objetivo acordado se guarda en `monitoring_brief`
para la clasificación y la revisión. Reenviar el mismo UUID con el mismo mensaje
recupera la sesión guardada. Las solicitudes sin UUID mantienen la creación directa
del plan. La descarga aún requiere aprobar la propuesta vigente.

Después de una búsqueda, el chat puede mostrar cifras de una ronda, comparar dos rondas
o citar hasta cinco mensajes de un tópico. Las rondas con resultados se numeran desde 1
en orden de ejecución. Los ejemplos usan la versión vigente del tópico salvo que se
indique una anterior. Las cifras, los extractos y sus referencias salen del resultado
guardado en la sesión. Estas consultas se ejecutan sin aprobación.

Las propuestas nuevas prefieren BERTopic. El plan muestra el método antes de la
aprobación. Con un worker compatible, la API descarga y clasifica los mensajes,
y guarda el corpus antes de encolar la agrupación. El worker guarda los grupos.
El chat retoma el nombrado y la autorrevisión con `POST /api/sessions/{id}/resume-grouping`
cuando la sesión está en `grouped`. La operación se reclama por revisión y se
puede retomar al reabrir el chat sin volver a descargar. En local, BERTopic puede ejecutarse en la API si están
instaladas las dependencias. Si al armar el plan no hay BERTopic, el plan ofrece KMeans.
La división de un tópico existente sigue usando la herramienta de subdivisión dinámica.
El inicio directo por API sin UUID conserva KMeans.

Para descubrir temas en una ronda guardada, el chat puede proponer `explore_topics`.
La propuesta identifica la ronda y una muestra de entre 20 y 300 mensajes, limitada al
corpus disponible. Tras aprobar, esa muestra pasa al script original de BERTopic Explorer
en el worker. El chat muestra el resultado exploratorio y conserva la ronda original.

La espera de aprobación se guarda como estado en la base y no mantiene una petición
abierta. La aprobación reclama la propuesta de forma atómica antes de lanzar el grafo
actual. Repetir una aprobación devuelve el estado guardado. La ejecución del piloto
todavía ocurre dentro de esa petición. Si el proceso se corta durante una operación,
la sesión guarda su último estado y no vuelve a ejecutar por un reintento. La
recuperación de operaciones en curso queda para el worker.

### `GET /api/health`
`{"status": "ok", "version": "0.1.0"}`

Análisis rápido admite `background: true` en `POST /api/runs` cuando el método figura
en `background_methods` de `/api/options`. La API devuelve HTTP 202 con el ID para
seguir la corrida en `GET /api/runs/{id}` y consultar su traza. Para cancelar, el
propietario usa `POST /api/runs/{id}/cancel`. La ejecución síncrona de K-means y LDA
sigue disponible. [Configuración del worker](worker.md)

### `GET /api/options`
Lo que la interfaz puede ofrecer:

```json
{
  "methods": ["kmeans", "lda"],
  "llm_available": true,
  "llm_provider": "anthropic",
  "llm_model": "claude-opus-5-5",
  "llm_models": [{"id": "claude-opus-5-5", "label": "claude-opus-5-5"}],
  "dataset": "tweets.csv",
  "dataset_has_labels": true
}
```

`methods` incluye `bertopic` solo si está instalado (en Vercel no lo está).
`llm_available` es `false` si no hay proveedor o falta la API key. `llm_models` son los modelos
que se pueden elegir, con el de `LLM_MODEL` primero: con `LLM_PROVIDER=groq`, `gpt-oss-120b` y
`gpt-oss-20b` (`MODEL_CATALOG` en `config.py`); con otro proveedor, solo `LLM_MODEL`. El pedido
de `POST /api/runs` acepta `"model"` con uno de esos ids; otro responde 400.

### `POST /api/runs`
Ejecuta el agente. Pedido (solo `theme` es obligatorio):

```json
{
  "theme": "elecciones presidenciales",
  "keywords": null,
  "method": "kmeans",
  "n_topics": 4,
  "n_subtopics": 2,
  "depth": 2,
  "max_tweets": 2000,
  "since": null,
  "until": null,
  "use_llm": true,
  "evaluate": true
}
```

| Campo | Valores | Default |
|---|---|---|
| `keywords` | lista de strings; `null` = las propone el LLM | `null` |
| `method` | `kmeans`, `lda`, `bertopic` | `kmeans` |
| `n_topics` | 2 a 15, o `null` (automático) | `null` |
| `n_subtopics` | 2 a 10, o `null` | `null` |
| `depth` | 1 a 3 | 2 |
| `max_tweets` | 10 a 5000 | 2000 |
| `use_llm` | sin LLM, los nombres son términos frecuentes | `true` |
| `evaluate` | calcula métricas si el dataset tiene etiquetas | `true` |

Respuesta:

```json
{
  "theme": "elecciones presidenciales",
  "method": "kmeans",
  "llm": "claude-opus-5-5",
  "keywords": ["elecciones", "debate", "..."],
  "keyword_plan": {
    "source": "grounded",
    "proposed": ["elecciones", "debate", "sufragio"],
    "probe_hits": {"elecciones": 40, "debate": 80, "sufragio": 0},
    "n_probe": 271,
    "discarded": ["sufragio"],
    "added": ["julian paredes"],
    "final": ["elecciones", "debate", "julian paredes"],
    "hits": {"elecciones": 40, "debate": 80, "julian paredes": 54}
  },
  "stats": {"seconds": 24.1, "n_tweets": 289, "llm_calls": 11, "llm_cache_hits": 0},
  "topics": [
    {
      "path": "1", "name": "Debate presidencial", "description": "...",
      "level": 1, "n_tweets": 96, "share_of_parent": 0.33, "share_of_total": 0.33,
      "sample_tweet_ids": ["t00012", "t00187", "t00230"]
    },
    {"path": "1.1", "level": 2, "...": "..."}
  ],
  "assignments": [
    {"id": "t00012", "topic_path": "1.1", "topic": "Debate presidencial",
     "subtopic": "Desempeño de los candidatos", "text": "..."}
  ],
  "metrics": {
    "topics": {"n": 289, "ari": 0.45, "nmi": 0.58, "matched_accuracy": 0.6, "matching": {"...": "..."}},
    "subtopics": {"...": "..."}
  }
}
```

`topics` es una lista plana ordenada por `path`. El árbol se arma con el `path`: `1.2` es
hijo de `1`. `metrics` es `null` si el dataset no tiene etiquetas o si `evaluate` es `false`.

El pedido acepta además `run_id` (8 a 64 letras, números, `-` o `_`): un id generado por la
web para consultar la traza mientras la corrida avanza. La respuesta lo devuelve en `run_id`;
si no se manda, la API genera uno.

### Páginas

| Ruta | Qué muestra |
|---|---|
| `/` | formulario y resultados del análisis. Mientras corre, muestra los pasos a medida que terminan; al terminar, enlaza al detalle guardado |
| `/historial` | corridas del equipo (estado, autor, fecha, mensajes, costo), con filtro "Mis corridas" y paginado; se refresca sola si hay corridas en curso |
| `/corridas/[id]` | una corrida guardada: temas, mensajes, calidad y **Ejecución** (la traza en cascada: cada paso con su duración, tokens y costo; se abre para ver entradas, salidas y prompts). Quien la ejecutó puede borrarla. Si está en curso o falló, muestra la ejecución hasta donde llegó |
| `/login` | ingreso con Google |

Todas comparten la barra lateral (`components/app-shell.tsx`). La traza se dibuja en
`components/trace-view.tsx` a partir de `GET /api/runs/{id}/trace`.

### Login

Con Supabase configurado, la web pide ingresar con Google y la API exige el token de la
sesión (`Authorization: Bearer ...`) en todos los endpoints salvo `/api/health` y
`/api/options`. Solo entran los emails de `ALLOWED_EMAILS`. Detalle en [auth.md](auth.md).

### Historial (requiere base de datos; ver [database.md](database.md))

| Endpoint | Devuelve |
|---|---|
| `GET /api/runs?limit=20&offset=0&mine=false` | `{"runs": [...], "total": n}`, la más reciente primero; con `mine=true`, solo las del usuario. Cada corrida: `id`, `user_email`, `status`, `theme`, `method`, `llm`, `keywords`, `created_at`, `finished_at`, `n_tweets`, `cost_usd` |
| `GET /api/runs/{id}` | lo anterior más `params`, `stats`, `metrics`, `error`, `topics` y `assignments` (mismo formato que la respuesta de `POST /api/runs`) |
| `DELETE /api/runs/{id}` | 204; borra la corrida con su traza. Solo quien la ejecutó (403 si es de otro) |
| `GET /api/runs/{id}/trace` | `{"summary": {...}, "spans": [...]}`: estado, duración, tokens, costo, eventos y errores, más cada paso. Mientras la corrida está en curso trae los pasos terminados |

`status` es `running`, `succeeded`, `degraded` (se agotó `MAX_COST_USD`) o `failed`.
`/api/options` informa `history_available`.

Errores (cuerpo `{"detail": "mensaje"}`):

| Código | Cuándo |
|---|---|
| 422 | pedido inválido (p. ej. `depth` fuera de rango) |
| 404 | ningún mensaje coincide con las keywords |
| 400 | método no instalado (BERTopic en Vercel) |
| 503 | `use_llm: true` pero no hay LLM configurado; o el historial sin base de datos (o sin migrar) |
| 409 | ya existe una corrida con ese `run_id` |
| 502 | el LLM devolvió una respuesta que no respeta el esquema |

Una corrida con LLM tarda entre segundos y un par de minutos: la interfaz tiene que mostrar
un estado de carga.

## Desplegar en Vercel

1. **Variables de entorno** (Project → Settings → Environment Variables):
   para Groq (el LLM actual de la web), `LLM_PROVIDER=groq`, `LLM_MODEL=openai/gpt-oss-120b` y
   `GROQ_API_KEY`; el modelo se elige en el formulario. Para Claude, `ANTHROPIC_API_KEY` y
   opcionalmente `LLM_MODEL` y `LLM_EFFORT`. Ollama no está disponible en Vercel.
2. **Protección**: activar Deployment Protection (Vercel Authentication o contraseña) antes
   de compartir la URL. Cualquiera con acceso puede disparar llamadas al LLM con tu API key.
3. **Límites**: una función dura como máximo 300 s en el plan Hobby (`maxDuration` en
   `vercel.json`). BERTopic no entra en una función de Vercel (torch pesa ~480 MB).
4. **Archivos**: en Vercel solo `/tmp` es escribible. La API guarda ahí la caché del LLM, que
   se pierde entre ejecuciones. Para guardar el historial de corridas hace falta una base de
   datos (Postgres) o Vercel Blob.
5. **Datos reales**: no se suben al repo. Para usarlos en la app hay que guardarlos en un
   almacenamiento privado (p. ej. Vercel Blob) y apuntar `DATA_PATH` a ellos.

### Cómo se sirven la web y la API

`vercel.json` usa Vercel Services (beta): el servicio `web` construye `web/` con Next.js y
el servicio `api` sirve la app de FastAPI. Las reglas de `rewrites` mandan `/api/*` a la API
(que recibe la ruta completa, p. ej. `/api/health`) y todo lo demás a la web. Las dos quedan
en el mismo dominio, así que comparten la protección de Vercel y no hace falta CORS.
