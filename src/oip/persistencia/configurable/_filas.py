"""Filas de TAB-32 desde los tipos de CTR-36 y de vuelta, para las dos implementaciones."""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

from oip.catalogos import Nivel, Resultado
from oip.evaluacion.contexto import ErrorSerializacion
from oip.persistencia.configurable.protocolo import (
    Avance,
    Cambio,
    CambioNuevo,
    OfertaVigente,
    VersionGuardada,
)
from oip.persistencia.configurable.tablas import TipoCambio, config_change
from oip.persistencia.repositorios._columnas import Fila, instante_utc, normalizar, utc

__all__ = [
    "ORDEN_DE_RESULTADOS",
    "cambio_de_fila",
    "fila_avance",
    "fila_cambio",
    "oferta_de_fila",
    "si_se_puede_leer",
    "version_de_fila",
]

_log = logging.getLogger("oip.configurable")

#: Primero lo que se ve en Oportunidades, después lo que espera revisión y al final lo demás.
ORDEN_DE_RESULTADOS = {
    r.value: i
    for i, r in enumerate(
        (
            Resultado.NIVEL_ASIGNADO,
            Resultado.REVISION_MANUAL,
            Resultado.SIN_NIVEL,
            Resultado.SOLO_REFERENCIA,
            Resultado.DESCARTADA,
            Resultado.RECHAZADA_VALIDACION,
        )
    )
}


@contextmanager
def si_se_puede_leer() -> Iterator[None]:
    """Deja pasar una evaluación guardada que no se puede leer, con aviso en el log. El error cita
    la ruta del campo, nunca su valor (DEC-181)."""
    try:
        yield
    except ErrorSerializacion as error:
        _log.warning("una evaluación guardada no se puede leer (%s)", error)


def fila_cambio(id_version: int, cambio: CambioNuevo, ahora: dt.datetime) -> Fila:
    fila = {
        "config_version_id": id_version,
        "base_version_id": cambio.base,
        "kind": cambio.tipo.value,
        "restored_version_id": cambio.restaurada,
        "author": cambio.autor.strip(),
        "note": None if cambio.nota is None else cambio.nota.strip(),
        "created_at": instante_utc(ahora, "ahora"),
        "recalculates": cambio.recalcula,
        "recalc_total": None,
        "recalc_done": None,
        "recalc_changed": None,
        "recalc_finished_at": None,
    }
    return normalizar(config_change, fila)


def fila_avance(avance: Avance) -> Fila:
    fin = avance.terminado_en
    return {
        "recalc_total": avance.total,
        "recalc_done": avance.hechas,
        "recalc_changed": avance.cambiaron,
        "recalc_finished_at": None if fin is None else instante_utc(fin, "terminado_en"),
    }


def cambio_de_fila(fila: Mapping[str, Any]) -> Cambio:
    fin = fila["recalc_finished_at"]
    return Cambio(
        version=fila["config_version_id"],
        base=fila["base_version_id"],
        tipo=TipoCambio(fila["kind"]),
        restaurada=fila["restored_version_id"],
        autor=fila["author"],
        nota=fila["note"],
        guardado_en=utc(fila["created_at"]),
        recalcula=fila["recalculates"],
        avance=None
        if fila["recalc_total"] is None
        else Avance(
            total=fila["recalc_total"],
            hechas=fila["recalc_done"],
            cambiaron=fila["recalc_changed"],
            terminado_en=None if fin is None else utc(fin),
        ),
    )


def version_de_fila(fila: Mapping[str, Any], cambio: Cambio | None) -> VersionGuardada:
    return VersionGuardada(
        id=fila["id"],
        version=fila["version"],
        sha256=fila["sha256"],
        archivo=fila["source_file"],
        cargada_en=utc(fila["loaded_at"]),
        cambio=cambio,
    )


def oferta_de_fila(
    fila: Mapping[str, Any], producto: str, ganancia: Decimal | None
) -> OfertaVigente:
    nivel = fila["alert_level"]
    return OfertaVigente(
        id=fila["id"],
        producto=producto,
        resultado=Resultado(fila["result"]),
        nivel=None if nivel is None else Nivel(nivel),
        ganancia=ganancia,
    )
