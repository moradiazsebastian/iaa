# `tests/`: tests automáticos

Se corren con `pytest -q`. No usan red ni API keys: el LLM se simula. La CI de GitHub los
ejecuta en cada push y pull request.

| Archivo | Qué prueba |
|---|---|
| `conftest.py` | Fixtures compartidas: `sample_csv` genera un dataset sintético chico en una carpeta temporal; `settings` arma una configuración sin LLM que escribe en carpetas temporales e ignora tu `.env` |
| `test_sources.py` | Búsqueda sin distinguir acentos ni mayúsculas, `limit` y orden por interacción, `sql()` solo de lectura, `labels()`, y que `ReplaySource` no muestre mensajes futuros |
| `test_clustering.py` | Vectores de norma 1, que dos grupos obvios se separen, que el clustering sea determinístico, y márgenes y términos principales |
| `test_graph.py` | Corrida completa sin LLM (todos los mensajes asignados, proporciones que suman 1, subtópicos que suman su tópico padre); corrida con `StubLLM` (se usan keywords, nombres y reasignaciones del LLM); y que `save_run` escriba todos los archivos |
| `test_metrics.py` | Particiones iguales con nombres distintos dan puntaje perfecto; `level()` recorta paths |
| `test_topic_models.py` | KMeans y LDA devuelven un tópico y una confianza por mensaje y son determinísticos; los outliers van al tópico más cercano con confianza 0; BERTopic arma una jerarquía en la que cada subtópico pertenece a un solo tópico. Este último se saltea si BERTopic no está instalado, como en la CI |
| `test_cli.py` | `foco compare` sin LLM escribe una fila por método y un `eval.json` por celda |
| `test_observability.py` | El tracer: spans anidados, errores, eventos, costo y presupuesto, caché, truncado de prompts, propagación a hilos, archivo JSONL que sobrevive a un corte |
| `test_tracing.py` | La instrumentación de punta a punta con un modelo falso que reporta tokens: árbol conectado, totales, caché, presupuesto que degrada, tope de reasignación, errores, límite de recursión y `foco trace` |
| `test_db.py` | Migraciones iguales a los modelos, URL de Supabase, ciclo de vida de una corrida con su traza, corrida fallida, historial paginado, borrado en cascada, endpoints de historial y que una base sin migrar no frene el análisis. Corre con SQLite y, en la CI, con Postgres |
| `test_auth.py` | Login: tokens de Supabase válidos e inválidos (vencidos, sin sesión, otra clave, sin firma, claves asimétricas), lista de emails, y en la API el login exigido, el autor de cada corrida y el borrado solo por el autor |
| `test_api.py` | Endpoints de la API: salud, opciones, una corrida sin LLM con métricas, y los errores 503 (sin LLM), 404 (sin mensajes) y 422 (pedido inválido); además, que `api/index.py` exponga la misma app |

## `StubLLM`

En `test_graph.py`. Reemplaza a `LLM.structured()` con respuestas fijas que tienen la forma
de cada esquema. Para eso lee del prompt los `cluster_id=` y los índices `[n]`. Si se cambia
el formato de los prompts, hay que actualizarlo.

## Para agregar un test

Crear `tests/test_<algo>.py` con funciones `test_*`. Para un test que corra el agente, usar
la fixture `settings` y pasar `llm=StubLLM(settings)` si hace falta simular el LLM.
