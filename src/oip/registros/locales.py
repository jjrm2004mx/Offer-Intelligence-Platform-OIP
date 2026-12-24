"""En cuánto se vende algo cerca, tal como lo escribe Jesús en el tablero (CMP-105; DEC-374).

Funciones puras, sin reloj ni I/O. Hay dos cosas que escribir: el **estimado** (en cuánto lo
vendería él; RN-016) y un **anuncio** (lo que otro pide o ya cobró por lo mismo; RN-014, RN-016).
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Collection
from dataclasses import dataclass
from decimal import Decimal

from oip.catalogos import Condicion
from oip.entradas.capturas import Moneda
from oip.registros.compras import Revision, _fecha, _Lector, _monto

__all__ = ["AnuncioEscrito", "EstimadoEscrito", "revisar_anuncio", "revisar_estimado"]

_CAMBIO = re.compile(r"[0-9]{1,2}(\.[0-9]{1,6})?")
_MAL_ESCRITO = "Escribe solo la cantidad, por ejemplo 850 o 31.54."
_MAL_CAMBIO = "Escribe cuántos pesos vale un dólar, por ejemplo 18.50."


@dataclass(frozen=True, slots=True)
class EstimadoEscrito:
    """El formulario de "En cuánto lo venderías"."""

    precio: str = ""
    condicion: str = Condicion.NEW.value


@dataclass(frozen=True, slots=True)
class AnuncioEscrito:
    """El formulario de un anuncio. ``vendido`` es ``"si"`` o vacío."""

    precio: str = ""
    moneda: str = Moneda.USD.value
    cambio: str = ""
    ciudad: str = ""
    condicion: str = Condicion.NEW.value
    fecha: str = ""
    vendido: str = ""


def _condicion(texto: str) -> Condicion:
    try:
        return Condicion(texto)
    except ValueError:
        raise ValueError("Elige en qué estado está.") from None


def _moneda(texto: str) -> Moneda:
    try:
        return Moneda(texto)
    except ValueError:
        raise ValueError("Elige la moneda.") from None


def _ciudad(texto: str, ciudades: Collection[str]) -> str:
    if texto not in ciudades:
        raise ValueError("Elige la ciudad.")
    return texto


def _cambio(texto: str) -> Decimal:
    """Pesos por dólar. Menos de 1 es que se escribió al revés (dólares por peso)."""
    if not _CAMBIO.fullmatch(texto) or Decimal(texto) < 1:
        raise ValueError(_MAL_CAMBIO)
    return Decimal(texto)


def revisar_estimado(escrito: EstimadoEscrito) -> Revision:
    """``precio`` y ``condicion``, o el error de cada uno."""
    lector = _Lector()
    lector.leer("precio", _monto, escrito.precio, cero=False, vacio="Escribe en cuánto.")
    lector.leer("condicion", _condicion, escrito.condicion)
    return lector.revision()


def revisar_anuncio(escrito: AnuncioEscrito, ciudades: Collection[str], hoy: dt.date) -> Revision:
    """``precio``, ``moneda``, ``cambio`` (solo en pesos), ``ciudad`` (de las de la configuración),
    ``condicion``, ``fecha`` y ``vendido``, o el error de cada uno."""
    lector = _Lector()
    lector.leer(
        "precio",
        _monto,
        escrito.precio,
        cero=False,
        vacio="Escribe el precio del anuncio.",
        mal=_MAL_ESCRITO,
    )
    lector.leer("moneda", _moneda, escrito.moneda)
    lector.valores["cambio"] = None
    if lector.valores.get("moneda") is Moneda.MXN:
        lector.valores.pop("cambio")
        lector.leer("cambio", _cambio, escrito.cambio)
    lector.leer("ciudad", _ciudad, escrito.ciudad, ciudades)
    lector.leer("condicion", _condicion, escrito.condicion)
    lector.leer("fecha", _fecha, escrito.fecha, hoy)
    lector.valores["vendido"] = escrito.vendido == "si"
    return lector.revision()
