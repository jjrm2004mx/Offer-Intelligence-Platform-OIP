"""Tipos comunes de la parte A en el Core (design.md §7, TAB-21 y TAB-22)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

__all__ = ["EstadoTrabajo", "Resultado", "TipoTrabajo", "a_utc", "exigir_instante"]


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


def exigir_instante(valor: object, nombre: str) -> datetime:
    """``valor`` si es un ``datetime`` con zona; si no, ``TypeError``."""
    if not isinstance(valor, datetime) or valor.utcoffset() is None:
        raise TypeError(f"{nombre} debe ser un datetime con zona")
    return valor


def a_utc(valor: datetime, nombre: str) -> datetime:
    """El instante en UTC: sumar y restar en UTC no cambia con el horario de verano."""
    return exigir_instante(valor, nombre).astimezone(UTC)
