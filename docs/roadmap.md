# Plan de trabajo

Hacia dónde va Foco Social y en qué estado está cada parte. Actualizado al 30/11/2026.

Actualización del 03/12/2026: ampliados los topes editables del chat (2000 mensajes en X,
5000 en dataset y 100 solicitudes), clasificación de hasta 2000 mensajes y grafo de
2000 pasos. El asistente renderiza Markdown y las subdivisiones prefieren BERTopic con
parámetros adaptados al corpus y respaldo trazado, conservando las acciones y el worker.
Los prompts y las propuestas iniciales de respaldo se mantienen.

## Vista general

```
Línea A · agente y CLI         Línea B · plataforma web
────────────────────────       ─────────────────────────────────────
Fase 1  Observabilidad ───┬──► Fase 3  Base de datos (Supabase)
        │                 │            │
Fase 2  Calidad del agente│            ▼
                          │    Fase 4  Worker (BERTopic, sin límite de 300 s)
                          │            │
                          └──► Fase 5  Interacción con el LLM
                                       │
                               Fase 6  Operación
```

| Fase | Línea | Tamaño | Estado |
|---|---|---|---|
| 0. Ordenar el repositorio | — | S | ✅ hecha (falta borrar ramas viejas) |
| 1. Observabilidad | A | M | ✅ hecha |
| 2. Calidad del agente | A | M | parcial, falta validación comparativa |
| 3. Base de datos y usuarios | B | L | ✅ hecha |
| 4. Worker para BERTopic y corridas largas | B | M | BERTopic probado en el worker local, falta desplegar |
| 5. Interacción con el LLM | B | L | ciclo de monitoreo integrado, quedan otras acciones |
| 6. Operación | — | S, continua | pendiente |

- **Las dos líneas avanzan en paralelo.** La A es código del agente y la puede llevar quien
  trabaja en la CLI. La B es la parte web.
- **Dependencias:** la fase 3 usa el tracer de la fase 1 para guardar las trazas. La 4 usa
  la base para correr análisis en segundo plano. El chat de monitoreo funciona con la persistencia
  de la fase 3. Las corridas largas siguen pendientes en la fase 4.
- **Tamaño:** S = pocos días, M = una o dos semanas, L = varias semanas, con dedicación
  parcial.
- **Cómo se trabaja:** cada paso en su rama (`feature/...`), con PR a `main`. La rama
  `feature/cli` queda solo como registro del despliegue inicial: no se mergea ni se borra.

## Fase 0: ordenar el repositorio ✅

- PR #5 (benchmark de Boca) mergeado: trae las métricas de relevancia que usa la fase 2.
- Se trabaja todo desde `main`.
- **Pendiente:** borrar las ramas ya mergeadas (`feature/web-app`, `feature/web-ui`,
  `feature/observability`, `feature/database`, `docs/cli-branch`, `feature/ops-supabase`,
  `fix/css-desactualizado`).

## Fase 1: observabilidad ✅ · Línea A

Cada corrida se puede ver paso a paso, con tiempo, tokens y costo. Detalle en
[observability.md](observability.md).

- Tracer con spans, eventos y costo acumulado; destinos JSONL, memoria y base de datos.
- Cada llamada al LLM registra su tarea (`plan_keywords`, `label_topics`, `reassign`), los
  tokens y si salió de la caché.
- `MAX_COST_USD`: al agotarse el presupuesto, la corrida sigue sin LLM y queda como
  `degraded`.
- `foco trace <corrida>` muestra el árbol con duración, tokens y costo.

## Fase 2: calidad del agente ⏳ · Línea A

**Objetivo:** que el agente no pierda temas enteros, y elegir modelos con datos.

**Por qué:** en las pruebas con los datos de Boca, las keywords que propuso el LLM no
cubrieron el subtema "Debate", así que esos mensajes nunca se recuperaron. Además, Claude
Opus 5.5 cuesta unos USD 0,28 por corrida, contra ~USD 0,01 de un modelo abierto como
`gpt-oss-120b` por API.

| Paso | Qué |
|---|---|
| 2.1 ✅ | **Keywords basadas en los datos.** El LLM propone una primera lista, se hace una búsqueda de sondeo, y el LLM **elige y amplía** viendo cuántos mensajes trajo cada keyword y los términos frecuentes de esos mensajes. Span `probe` y evento `keywords_refined`. En el dataset de ejemplo, la cobertura pasó de ~10 % a 72–85 % con `gpt-oss-120b` y de 40 % a 65 % con `qwen2.5:7b` (ver [bitacora.md](bitacora.md)). |
| 2.2 | **Prompt de keywords:** palabras o frases cortas, sin años ni hashtags inventados, que cubran los subtemas. |
| 2.3 | **Medir lo que se pierde.** `foco eval` informa la **cobertura**: qué parte de los mensajes etiquetados se recuperó, con las métricas de relevancia del PR #5. Así un tema perdido baja el puntaje. |
| 2.4 ✅ | **Proveedor y modelo por tarea:** `LLM_TASKS` permite configurar cada ruta. Ver [modelos por etapa](llm.md#modelos-por-etapa). |
| 2.5 ◐ | *(parcial: proveedor `groq` con modo estricto, precios de `gpt-oss` y reintentos ante el 429; falta el modo estricto para otros proveedores)* **Salida estricta y proveedores abiertos.** Mandar `strict: true` en el esquema JSON cuando el proveedor lo soporte, para que el modelo no pueda devolver un JSON inválido. Agregar los precios de `gpt-oss` a la tabla de costos. Reintentar con espera ante el error `429` (límite de pedidos), que es común en planes gratuitos. |
| 2.6 | **Prueba con `gpt-oss`:** `gpt-oss-120b` en Groq (plan gratuito) y `gpt-oss-20b` local con Ollama. **Antes de mandar tweets reales a Groq, revisar su contrato de servicio sobre uso de datos.** |
| 2.7 | **`foco compare` por modelo** sobre los datos de Boca: Claude Opus 5.5, `gpt-oss-120b` (Groq), `gpt-oss-20b` (Ollama), `qwen2.5:7b` y un híbrido. Mide cobertura, ARI, tiempo y costo real tomado de la traza. |

**Terminado cuando:**
- La cobertura sobre Boca mejora respecto de la versión actual.
- Hay una tabla que justifica qué modelo usar en cada tarea.
- Si `gpt-oss-20b` rinde parecido al 120b, queda documentada la opción gratuita en local.

### Modelos abiertos: datos de referencia

Precios leídos en las páginas oficiales el 29/11/2026; cambian seguido.

| Proveedor | Modelo | USD por millón de tokens (entrada / salida) | Notas |
|---|---|---|---|
| Groq | `gpt-oss-120b` | 0,15 / 0,60 | Modo estricto garantizado en `gpt-oss`. Plan gratuito con límites por minuto y por día; no pide tarjeta |
| Groq | `gpt-oss-20b` | 0,075 / 0,30 | |
| DeepInfra | `Llama-3.3-70B` | 0,10 / 0,32 | El más barato; no guarda ni entrena con los datos |
| Fireworks AI | `GPT OSS 120B` | 0,15 / 0,60 | Retención cero por defecto; modo de gramáticas |
| Together AI | `gpt-oss-120B` | 0,15 / 0,60 | |

- **Licencia:** `gpt-oss-120b` y `gpt-oss-20b` son de pesos abiertos (Apache 2.0). Se
  pueden descargar, modificar y ajustar (*fine-tuning*) gratis. El 120b necesita una GPU de
  ~80 GB; el 20b, unos 16 GB (en una GPU de 10 GB corre repartido con la RAM, más lento).
- **Cómo probar Groq hoy, sin cambios en el código:** el proveedor `openai` con la URL de
  Groq.
  ```env
  LLM_PROVIDER=openai
  LLM_MODEL=openai/gpt-oss-120b
  LLM_BASE_URL=https://api.groq.com/openai/v1
  OPENAI_API_KEY=<key de Groq>
  ```
  Requiere `pip install -e ".[openai]"`. Hasta el paso 2.5, la traza muestra costo 0 para
  este modelo, y el esquema JSON no es estricto.
- **Ollama en una GPU de 10 GB:** conviene que el modelo entre entero contando el contexto
  (por ejemplo, un 14B con `LLM_NUM_CTX=8192`).

## Fase 3: base de datos y usuarios ✅ · Línea B

Historial de corridas con su traza, visible en la web, solo para el equipo. Detalle en
[database.md](database.md) y [auth.md](auth.md).

- Supabase (Postgres) desde el Marketplace de Vercel; SQLAlchemy y migraciones con Alembic
  (`foco db upgrade`). Row Level Security en todas las tablas.
- La API guarda cada corrida, con sus tópicos, asignaciones, métricas y traza.
- Login con Google y lista de emails permitidos (`ALLOWED_EMAILS`); la API verifica el JWT.
- Web: historial, detalle de corrida y pestaña "Ejecución" con la traza en cascada.
- GitHub Actions: tests contra Postgres, consulta para que la base no se pause y respaldo
  semanal cifrado.

## Fase 4: worker para BERTopic y corridas largas · Línea B

**Objetivo:** usar BERTopic y correr análisis de más de 300 s desde la web. La función de
la API está configurada para 300 s. El worker lleva las dependencias de BERTopic en
una imagen aparte.

| Paso | Qué |
|---|---|
| 4.1 ✅ | `Dockerfile.worker` incluye BERTopic, PyTorch para CPU y el modelo de embeddings. La imagen construida completó una corrida de prueba sin acceso a la red. |
| 4.2 ◐ | Supabase está en `0007` con RLS. Cloud Run ejecuta una instancia del worker y Supabase recibe su señal con K-means, LDA y BERTopic. Queda habilitar la cola en la API y probar una corrida desde la web de producción. |
| 4.3 ✅ | **Corridas en segundo plano de Análisis rápido.** La API encola en Supabase. El worker reclama la corrida de forma atómica y guarda la traza. La web actualiza el estado y permite cancelarla. |
| 4.4 ◐ | BERTopic aparece en el formulario cuando un worker activo anuncia que lo tiene disponible. Una corrida local completa procesó 200 mensajes del dataset sintético. Falta repetirla en el entorno desplegado. |
| 4.5 | *(opcional)* Modelo abierto para la reasignación. Se decide con los resultados del paso 2.7: si `gpt-oss` por API funciona bien, no hace falta el worker para esto. |

**Terminado cuando:** una corrida con BERTopic sobre los datos de Boca termina desde la
web, aunque tarde más de 5 minutos, y se ve paso a paso.

## Fase 5: interacción con el LLM · Línea B

El chat de monitoreo ya permite conversar sobre los resultados, cambiar consultas antes de aprobar,
iterar con autorrevisión y aprobar por separado una nueva descarga, una división dinámica o una
reclasificación sobre los mensajes guardados. El resultado conserva versiones y el resumen del
encabezado acumula la contribución y el costo de cada ronda. Las búsquedas sugeridas se pueden
pedir por texto. Ver [guía del chat](web.md#sesiones-de-monitoreo).

| Paso | Qué |
|---|---|
| 5.1 | **Chat sobre análisis rápido (legacy).** Conversar desde el detalle de una corrida de `/api/runs` sigue pendiente. Las sesiones de monitoreo guardan los turnos en su propio estado. |
| 5.2 ◐ | **Acciones desde el chat.** Ya permite proponer consultas y dividir tópicos. Queda renombrar o unir tópicos con historial de versiones. |
| 5.3 ◐ | **Intervención del analista.** El chat guarda aprobaciones por propuesta. Las corridas en segundo plano de Análisis rápido se pueden cancelar. Queda evaluar la interrupción de acciones del chat. |
| 5.4 | **Valoración por tópico** (👍/👎 y comentario), guardada en una tabla `feedback`. Es el KPI de precisión del PR/FAQ. |
| 5.5 | **Respaldo en tiempo de ejecución.** Si Decisions falla, el lote usa reglas locales. Queda evaluar el modelo estructurado como alternativa intermedia cuando alcance el presupuesto. |
| 5.6 ◐ | **Contexto para la primera consulta.** El chat explora una página en X ante un evento reciente con una entidad identificable, dentro del presupuesto de la sesión. Queda medir el aporte sobre eventos etiquetados. |
| 5.7 ◐ | **Streaming del texto del agente.** SSE transmite respuestas conversacionales y autorrevisión cuando hay margen sin un tope explícito de costo. El primer plan muestra una explicación construida con la propuesta validada. Los controles aparecen con el estado persistido. |
| 5.8 ✓ | **Conversación previa al plan.** El chat responde o pide una aclaración cuando corresponde. Conserva los turnos y reutiliza el objetivo acordado en el análisis. |
| 5.9 ✓ | **Consultas sobre resultados guardados.** El chat puede consultar cifras, comparar rondas y mostrar ejemplos de una versión de un tópico. |
| 5.10 ◐ | **BERTopic en el chat.** La API descarga y clasifica el corpus. El worker de Cloud Run ejecuta la agrupación y la API termina el análisis. El cambio está desplegado. Queda verificar una búsqueda real en producción. |
| 5.11 ✓ | **BERTopic Explorer.** La skill de Facundo Calabró está disponible como submódulo para explorar muestras de corpus locales sin una consulta previa. [BERTopic Explorer](../README.md#bertopic-explorer). |
| 5.12 ◐ | **Exploración desde el chat.** El agente puede proponer una muestra de una ronda guardada y el worker ejecuta la skill original tras la aprobación. Queda verificar la imagen actualizada en producción. |

**Terminado cuando:** un analista ajusta las keywords antes de buscar, conversa sobre el
resultado, une dos tópicos desde el chat y deja su valoración, y todo queda en la traza y en
el historial.

## Fase 6: operación (continua)

- Ya hay presupuesto acumulado por sesión de monitoreo. Quedan las cuotas de gasto y el límite de corridas por usuario.
- Retención: borrar trazas y prompts de más de N días, porque contienen tweets.
- Datasets propios en un Storage privado (subir CSV de tweets reales).
- Revisar el tamaño de la función en Vercel con cada dependencia nueva (límite: 500 MB).
