"""Destino de trazas que escribe cada span en la base apenas termina.

Así la web puede consultar el avance de una corrida mientras corre, y la traza queda
guardada aunque la función se corte a la mitad.
"""

import logging
from typing import Any

from foco_social.db.store import RunStore

log = logging.getLogger(__name__)


class DatabaseSink:
    def __init__(self, store: RunStore) -> None:
        self.store = store

    def emit(self, span: dict[str, Any]) -> None:
        try:
            self.store.add_span(span)
        except Exception:
            # Una falla al guardar la traza no debe cortar el análisis
            log.exception("No se pudo guardar el span %s", span.get("name"))

    def close(self) -> None:
        pass
