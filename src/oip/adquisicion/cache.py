"""Caché de precio y disponibilidad (CMP-62; RN-010 v3 §4.2; A5).

Un dato se reutiliza si ``ahora − última consulta`` es **menor** que ``cache_hours.automatic``
(6 h) en la búsqueda automatizada o que ``cache_hours.request`` (1 h) para un cliente; la
re-consulta antes de salir a una tienda **nunca** usa caché.

Puro: los instantes llegan como parámetros (con zona); sin reloj, sin I/O.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum

from oip.adquisicion.tipos import TipoTrabajo, a_utc
from oip.configuracion import Adquisicion

__all__ = ["Proposito", "proposito_de", "vigente"]


class Proposito(StrEnum):
    """Para qué se necesita el dato."""

    AUTOMATICA = "AUTOMATICA"  # descubrimiento, seguimiento, ficha de Amazon
    CLIENTE = "CLIENTE"  # búsqueda por artículo (RN-011)
    RECONSULTA = "RECONSULTA"  # antes de salir a una tienda (RN-007)


_PROPOSITO = {
    TipoTrabajo.DISCOVER: Proposito.AUTOMATICA,
    TipoTrabajo.TRACK: Proposito.AUTOMATICA,
    TipoTrabajo.AMAZON: Proposito.AUTOMATICA,
    TipoTrabajo.REQUEST: Proposito.CLIENTE,
    TipoTrabajo.RECHECK: Proposito.RECONSULTA,
}


def proposito_de(tipo: TipoTrabajo) -> Proposito:
    """El propósito de un tipo de trabajo."""
    return _PROPOSITO[TipoTrabajo(tipo)]


def vigente(
    ultima_consulta: datetime | None, proposito: Proposito, ahora: datetime, cfg: Adquisicion
) -> bool:
    """``True`` si el dato de ``ultima_consulta`` se puede reutilizar a ``ahora``."""
    proposito = Proposito(proposito)
    ahora = a_utc(ahora, "ahora")
    if proposito is Proposito.RECONSULTA or ultima_consulta is None:
        return False
    horas = (
        cfg.cache_hours.automatic if proposito is Proposito.AUTOMATICA else cfg.cache_hours.request
    )
    return ahora - a_utc(ultima_consulta, "ultima_consulta") < timedelta(hours=horas)
