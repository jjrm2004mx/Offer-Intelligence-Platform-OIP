"""Envoltorios de presentación de la parte C (CMP-30; design.md CTR-08).

Cada uno lleva el valor guardado y su texto para mostrar. No redondea (el único formato de
montos y porcentajes es ``oip.dinero``) ni calcula reglas. No importa ``fastapi``, ``jinja2``
ni ``sqlalchemy``.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from decimal import Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from oip.dinero import formatear_monto, formatear_porcentaje
from oip.lectura import textos

__all__ = ["Codigo", "Momento", "Monto", "Porcentaje"]

# Abreviaturas fijas: no dependen del *locale* del sistema.
_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


@dataclass(frozen=True, slots=True)
class Monto:
    """Monto guardado y su texto en USD (``$1,234.50``)."""

    valor: Decimal
    texto: str

    @classmethod
    def de(cls, valor: Decimal) -> "Monto":
        return cls(valor=valor, texto=formatear_monto(valor))


@dataclass(frozen=True, slots=True)
class Porcentaje:
    """Porcentaje sin redondear y su texto con 1 decimal (``75.6 %``)."""

    valor: Decimal
    texto: str

    @classmethod
    def de(cls, valor: Decimal) -> "Porcentaje":
        return cls(valor=valor, texto=formatear_porcentaje(valor))


@dataclass(frozen=True, slots=True)
class Codigo:
    """Código del catálogo y su etiqueta en español."""

    codigo: str
    texto: str

    @classmethod
    def de(cls, codigo: StrEnum | str) -> "Codigo":
        valor = codigo.value if isinstance(codigo, StrEnum) else codigo
        return cls(codigo=valor, texto=textos.etiqueta(codigo))

    @classmethod
    def de_comercio(cls, codigo: str) -> "Codigo":
        return cls(codigo=codigo, texto=textos.comercio(codigo))


@dataclass(frozen=True, slots=True)
class Momento:
    """Instante en UTC, su texto en la zona de PAR-01 y su antigüedad contra ``al``."""

    utc: datetime
    texto: str
    relativo: str

    @classmethod
    def desde(cls, utc: datetime, zona: str | tzinfo, al: datetime) -> "Momento":
        """``utc`` y ``al`` deben llevar zona; si no, ``ValueError``. ``zona`` es el nombre
        IANA de PAR-01 (``America/Tijuana``) o un ``tzinfo``."""
        _exigir_con_zona(utc, "el instante")
        _exigir_con_zona(al, "el instante de referencia")
        if isinstance(zona, str):
            zona = ZoneInfo(zona)
        local = utc.astimezone(zona)
        texto = f"{local.day} {_MESES[local.month - 1]} {local.year}, {local:%H:%M}"
        return cls(
            utc=utc.astimezone(UTC),
            texto=texto,
            relativo=_relativo(int((al - utc).total_seconds())),
        )


def _exigir_con_zona(instante: datetime, nombre: str) -> None:
    if not isinstance(instante, datetime):
        raise TypeError(f"{nombre} debe ser datetime, no {type(instante).__name__}")
    if instante.tzinfo is None or instante.utcoffset() is None:
        raise ValueError(f"{nombre} debe llevar zona horaria")


def _relativo(segundos: int) -> str:
    """Antigüedad: minutos hasta 59, horas hasta 23 y días desde 24 h (guía §11)."""
    minutos = max(segundos, 0) // 60
    if minutos < 1:
        return "hace un momento"
    if minutos < 60:
        return f"hace {minutos} min"
    horas = minutos // 60
    if horas < 24:
        return f"hace {horas} h"
    dias = horas // 24
    return "hace 1 día" if dias == 1 else f"hace {dias} días"
