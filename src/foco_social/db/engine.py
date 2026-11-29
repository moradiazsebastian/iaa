"""Conexión a la base de datos (Postgres en Supabase; SQLite en los tests)."""

from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.pool import NullPool

# Parámetros de conexión que entiende libpq. La URL que carga la integración de Supabase
# en Vercel trae además parámetros propios (p. ej. `supa=...`) que psycopg rechaza.
LIBPQ_PARAMS = {
    "sslmode",
    "sslrootcert",
    "sslcert",
    "sslkey",
    "connect_timeout",
    "application_name",
    "options",
    "target_session_attrs",
    "keepalives",
    "keepalives_idle",
}


def normalize_url(url: str) -> str:
    """Convierte una URL de Postgres al formato de SQLAlchemy + psycopg.

    `postgres://...?sslmode=require&supa=x` → `postgresql+psycopg://...?sslmode=require`.
    Las URLs que no son de Postgres (SQLite en los tests) quedan igual.
    """
    parts = urlsplit(url)
    if parts.scheme not in {"postgres", "postgresql", "postgresql+psycopg"}:
        return url
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k in LIBPQ_PARAMS])
    return urlunsplit(("postgresql+psycopg", parts.netloc, parts.path, query, parts.fragment))


@lru_cache(maxsize=4)
def get_engine(url: str) -> Engine:
    url = normalize_url(url)
    if url.startswith("sqlite"):
        engine = create_engine(url)

        @event.listens_for(engine, "connect")
        def _enable_foreign_keys(dbapi_connection, _record):
            # SQLite ignora las claves foráneas (y ON DELETE CASCADE) si no se activan
            dbapi_connection.execute("PRAGMA foreign_keys=ON")

        return engine
    # En funciones serverless cada ejecución abre su conexión: sin pool propio (NullPool).
    # El pooler de Supabase en modo transacción no admite prepared statements.
    return create_engine(url, poolclass=NullPool, connect_args={"prepare_threshold": None})
