"""Tipos comunes de la parte A en el Core (design.md §7, TAB-21 y TAB-22)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

__all__ = [
    "CODIGOS_SIN_CONSULTA",
    "EstadoTrabajo",
    "Resultado",
    "TipoTrabajo",
    "a_utc",
    "exigir_instante",
    "hubo_consulta",
]


class Resultado(StrEnum):
    """Resultado de una consulta del Worker (``crawl_log.outcome``; S-19)."""

    OK = "OK"
    ERROR = "ERROR"  # error temporal: sin respuesta en el tiempo de espera o 5xx
    BLOQUEADA = "BLOQUEADA"  # verificación, 403/429, acceso negado, demasiadas consultas


class TipoTrabajo(StrEnum):
    """Tipo de trabajo de la cola (``crawl_job.kind``)."""

    DISCOVER = "DISCOVER"  # descubrimiento por comercio y categoría
    TRACK = "TRACK"  # seguimiento de una publicación
    AMAZON = "AMAZON"  # ficha de Amazon de un producto confirmado
    RECHECK = "RECHECK"  # re-consulta antes de salir a una tienda (parte C)
    REQUEST = "REQUEST"  # búsqueda por artículo de un cliente (parte D)


class EstadoTrabajo(StrEnum):
    """Estado de un trabajo (``crawl_job.state``)."""

    PENDIENTE = "PENDIENTE"
    TOMADO = "TOMADO"
    HECHO = "HECHO"
    REINTENTO = "REINTENTO"
    FALLIDO = "FALLIDO"


#: ``errorCode`` del Worker que **no** son una consulta al comercio (CTR-24; precisión de T66
#: para G4): el Worker se detuvo antes de pedir la página (robots.txt la prohíbe, el comercio o
#: el escalón no se permiten, no hay extractor, falta la URL o no es del comercio). Quedan en la
#: bitácora para saber por qué falló el trabajo, pero no cuentan en la tasa de bloqueo ni en el
#: tope diario (``consultas`` del repositorio) y no se reintentan (``siguiente_intento``).
CODIGOS_SIN_CONSULTA = frozenset(
    {
        "ROBOTS_PROHIBE",
        "COMERCIO_DESCONOCIDO",
        "ACCESO_NO_PERMITIDO",
        "SIN_EXTRACTOR",
        "SIN_URL",
        "URL_FUERA_DE_DOMINIO",
    }
)


def hubo_consulta(codigo_error: str | None) -> bool:
    """``False`` si ``codigo_error`` dice que el Worker no llegó a consultar al comercio."""
    return codigo_error not in CODIGOS_SIN_CONSULTA


def exigir_instante(valor: object, nombre: str) -> datetime:
    """``valor`` si es un ``datetime`` con zona; si no, ``TypeError``."""
    if not isinstance(valor, datetime) or valor.utcoffset() is None:
        raise TypeError(f"{nombre} debe ser un datetime con zona")
    return valor


def a_utc(valor: datetime, nombre: str) -> datetime:
    """El instante en UTC: sumar y restar en UTC no cambia con el horario de verano."""
    return exigir_instante(valor, nombre).astimezone(UTC)
