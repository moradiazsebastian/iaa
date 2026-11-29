# Base de datos: `db/`

La app web guarda cada corrida en Postgres (Supabase): sus parámetros, tópicos, la
asignación de cada mensaje, las métricas y la traza paso a paso. La CLI no usa la base:
sigue escribiendo en `runs/`.

## Configuración

La API usa la base si encuentra una URL de conexión, en este orden:

1. `DATABASE_URL`
2. `POSTGRES_URL`, que es como la carga la integración de Supabase en Vercel

Sin ninguna de las dos, la API funciona igual que antes, sin historial
(`/api/options` informa `history_available: false`).

La URL que carga Vercel (`postgres://...?sslmode=require&supa=...`) se adapta sola:
`normalize_url` cambia el esquema al de SQLAlchemy y quita los parámetros que el driver no
entiende. Como esa URL pasa por el pooler de Supabase en modo transacción, la conexión
desactiva los *prepared statements* y no mantiene un pool propio (cada ejecución de la
función serverless abre su conexión).

## Crear o actualizar las tablas

```bash
# con DATABASE_URL en .env o en el entorno
foco db upgrade      # aplica las migraciones pendientes
foco db current      # muestra en qué migración está la base
foco db revision -m "agrega tabla feedback"   # genera una migración nueva (revisarla)
```

Las migraciones viven en `src/foco_social/db/migrations/versions/` y se aplican **a mano**,
no al desplegar: varias funciones arrancando a la vez podrían intentar migrar en paralelo.

Si la base todavía no tiene las tablas, el análisis desde la web funciona igual, pero no se
guarda; los endpoints de historial responden 503 con el aviso de correr `foco db upgrade`.

## Tablas

| Tabla | Clave | Contenido |
|---|---|---|
| `runs` | `id` | estado (`running`, `succeeded`, `degraded`, `failed`), temática, método, modelo, parámetros, keywords, `stats` (tiempo, tokens, costo), métricas, error, fechas, `user_id` |
| `topics` | `run_id`, `path` | nombre, descripción, nivel, cantidad de mensajes y proporciones |
| `assignments` | `run_id`, `tweet_id` | tópico asignado y texto del mensaje |
| `spans` | `run_id`, `id` | la traza: los mismos campos que `trace.jsonl` (ver [observability.md](observability.md)) |

Borrar una corrida borra en cascada sus tópicos, asignaciones y spans. Con el login activo,
`runs` guarda también quién la ejecutó (`user_id`, `user_email`; migración `0003`; ver
[auth.md](auth.md)).

**Seguridad:** Supabase publica las tablas del esquema `public` en su API REST, cuya clave
anónima llega al navegador. La migración inicial activa Row Level Security sin políticas en
todas las tablas, incluida `alembic_version` (la que crea Alembic para registrar la
migración aplicada; migración `0002`): esa API no puede leerlas ni escribirlas. El backend se conecta con el rol
dueño de la base y no se ve afectado. **Toda tabla nueva tiene que activar RLS en su
migración.**

## Cómo se usa desde la API

1. `POST /api/runs` crea la corrida con estado `running` antes de empezar. El `run_id` lo
   puede generar la web, para consultar el avance mientras espera.
2. Cada span se guarda apenas termina (`DatabaseSink`): `GET /api/runs/{id}/trace` muestra
   los pasos ya terminados aunque la corrida siga en curso.
3. Al terminar, `finish_run` guarda tópicos, asignaciones, métricas y estadísticas. Si la
   corrida falla, `fail_run` guarda el error y la traza queda hasta el paso que falló.

Una falla al guardar la traza o el resultado no corta el análisis: se registra en el log y
la respuesta llega igual.

## Archivos

| Archivo | Qué hace |
|---|---|
| `engine.py` | `normalize_url` y `get_engine` (conexión con Postgres o SQLite) |
| `models.py` | las tablas, con SQLAlchemy |
| `store.py` | `RunStore`: crear, completar, marcar fallida, listar, leer y borrar corridas |
| `sink.py` | `DatabaseSink`: destino de trazas que escribe en la tabla `spans` |
| `migrate.py` | migraciones con Alembic configurado desde código (sin `alembic.ini`) |
| `migrations/` | entorno de Alembic y versiones |

## Tests

`tests/test_db.py` corre contra SQLite siempre, y contra Postgres si existe
`TEST_DATABASE_URL`; la CI levanta un Postgres 16 y lo define. Cada test de Postgres usa un
esquema descartable. Un test compara las migraciones con los modelos: si se cambia un modelo
sin su migración, falla.
