"""Migraciones de la base con Alembic, configurado desde código (sin alembic.ini)."""

from pathlib import Path

from alembic import command
from alembic.config import Config

from foco_social.db.engine import normalize_url

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def alembic_config(url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    # Alembic interpola "%" en las opciones: hay que escaparlo (contraseñas con %)
    config.set_main_option("sqlalchemy.url", normalize_url(url).replace("%", "%%"))
    return config


def upgrade(url: str, revision: str = "head") -> None:
    command.upgrade(alembic_config(url), revision)


def current(url: str) -> None:
    command.current(alembic_config(url), verbose=False)


def new_revision(url: str, message: str) -> None:
    """Genera una migración comparando los modelos con la base (revisarla antes de usarla)."""
    command.revision(alembic_config(url), message=message, autogenerate=True)
