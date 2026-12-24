"""Lo que Jesús compró y vendió de verdad, contra lo que OIP calculó (CMP-101; DEC-370).

Funciones puras, sin reloj ni I/O: revisar lo escrito en el tablero, repartir lo pagado entre las
piezas y sacar la ganancia real. Todo con ``Decimal``; solo se redondean el costo de compra de las
piezas vendidas y el precio por pieza (``TipoMonto.COSTO_COMPRA``), una vez cada uno.

**Contra qué se compara:** con la ganancia ajustada de la evaluación en el canal por el que se
vendió, que es la cifra que el tablero llama "Ganas por unidad" (DEC-360). Esa cifra ya aparta una
reserva por devoluciones y por si baja el precio; en lo real esa reserva no existe, y por eso va en
su propio renglón.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from oip.catalogos import Canal
from oip.dinero import TipoMonto, redondear

__all__ = [
    "MAX_MONTO",
    "MAX_UNIDADES",
    "Calculado",
    "CompraEscrita",
    "Renglon",
    "Revision",
    "VentaEscrita",
    "comparar",
    "por_pieza",
    "repartir_costo",
    "revisar_compra",
    "revisar_venta",
]

MAX_UNIDADES = 9999
MAX_MONTO = Decimal("999999.99")
_CENTAVO = Decimal("0.01")
_ENTERO = re.compile(r"[1-9][0-9]{0,3}")
_MONTO = re.compile(r"\$? ?([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,9})(\.[0-9]{1,2})?")
_FECHA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_MAL_ESCRITO = "Escribe una cantidad en dólares, por ejemplo 31.54."


# --- Las cuentas -----------------------------------------------------------------------------


def por_pieza(total: Decimal, unidades: int) -> Decimal:
    """Lo que costó cada pieza, a centavos."""
    return redondear(TipoMonto.COSTO_COMPRA, total / unidades)


def repartir_costo(
    total: Decimal, unidades: int, ventas: Sequence[int]
) -> tuple[tuple[Decimal, ...], Decimal]:
    """Cuánto de lo pagado le toca a cada venta (en orden) y cuánto a lo que queda sin vender.

    Cada parte es la diferencia entre dos acumulados ya redondeados: al vender todo, las partes
    suman exactamente lo pagado, sin centavos perdidos."""
    if unidades < 1 or sum(ventas) > unidades or any(n < 1 for n in ventas):
        raise ValueError("no se pueden vender más piezas de las compradas")
    partes, vendidas, antes = [], 0, Decimal(0)
    for n in ventas:
        vendidas += n
        hasta = redondear(TipoMonto.COSTO_COMPRA, total * vendidas / unidades)
        partes.append(hasta - antes)
        antes = hasta
    return tuple(partes), total - antes


@dataclass(frozen=True, slots=True)
class Calculado:
    """Lo que la evaluación calculó **por pieza** en un canal."""

    precio_venta: Decimal
    costo_venta: Decimal
    costo_compra: Decimal
    reserva: Decimal  # devoluciones y castigo por baja
    ganancia: Decimal  # el margen ajustado: "Ganas por unidad"


@dataclass(frozen=True, slots=True)
class Renglon:
    """Un renglón de la comparación, por todas las piezas de la venta. ``calculado`` es ``None``
    si OIP no calculó ese canal."""

    concepto: str
    calculado: Decimal | None
    real: Decimal


def comparar(
    unidades: int, precio: Decimal, costo: Decimal, gastos: Decimal, calculado: Calculado | None
) -> tuple[Renglon, ...]:
    """De la venta a la ganancia, lo calculado junto a lo real. ``precio`` es por pieza; ``costo``
    (lo que costaron esas piezas) y ``gastos`` (comisión, envío…) son por todas. El último renglón
    es la ganancia."""

    def de(campo: str) -> Decimal | None:
        return None if calculado is None else getattr(calculado, campo) * unidades

    venta = precio * unidades
    renglones = [
        Renglon("Venta", de("precio_venta"), venta),
        Renglon("− Lo que costó", de("costo_compra"), costo),
        Renglon("− Gastos de vender", de("costo_venta"), gastos),
    ]
    if calculado is not None and calculado.reserva:
        renglones.append(Renglon("− Reserva por devoluciones y bajas", de("reserva"), Decimal(0)))
    return (*renglones, Renglon("= Ganancia", de("ganancia"), venta - costo - gastos))


# --- Lo escrito ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CompraEscrita:
    """El formulario de una compra, tal como se escribió."""

    unidades: str = "1"
    total: str = ""
    fecha: str = ""


@dataclass(frozen=True, slots=True)
class VentaEscrita:
    """El formulario de una venta, tal como se escribió."""

    canal: str = ""
    unidades: str = "1"
    precio: str = ""
    gastos: str = ""
    fecha: str = ""


@dataclass(frozen=True, slots=True)
class Revision:
    """``valores`` trae cada campo que sí se entendió (también con errores en otro, para la vista
    previa) y ``errores``, el mensaje de cada campo que no."""

    valores: Mapping[str, Any]
    errores: Mapping[str, str]


def _unidades(texto: str) -> int:
    if not _ENTERO.fullmatch(texto):
        raise ValueError(f"Escribe un número entero, de 1 a {MAX_UNIDADES}.")
    return int(texto)


def _monto(texto: str, *, cero: bool, vacio: str, mal: str = _MAL_ESCRITO) -> Decimal:
    if not texto:
        raise ValueError(vacio)
    leido = _MONTO.fullmatch(texto)
    if leido is None:
        raise ValueError(mal)
    valor = Decimal(leido[1].replace(",", "") + (leido[2] or ""))
    if not valor and not cero:
        raise ValueError("Tiene que ser más de cero.")
    if valor > MAX_MONTO:
        raise ValueError("Es demasiado: revisa los ceros.")
    return valor


def _fecha(texto: str, hoy: dt.date) -> dt.date:
    try:
        if not _FECHA.fullmatch(texto):
            raise ValueError
        fecha = dt.date.fromisoformat(texto)
    except ValueError:
        raise ValueError("Elige la fecha.") from None
    if fecha > hoy:
        raise ValueError("Esa fecha todavía no llega.")
    return fecha


class _Lector:
    def __init__(self) -> None:
        self.valores: dict[str, Any] = {}
        self.errores: dict[str, str] = {}

    def leer(self, campo: str, funcion: Any, *args: Any, **kwargs: Any) -> None:
        try:
            self.valores[campo] = funcion(*args, **kwargs)
        except ValueError as error:
            self.errores[campo] = str(error)

    def mal(self, campo: str, mensaje: str) -> None:
        self.valores.pop(campo, None)
        self.errores[campo] = mensaje

    def revision(self) -> Revision:
        return Revision(self.valores, self.errores)


def revisar_compra(escrita: CompraEscrita, hoy: dt.date) -> Revision:
    """``unidades``, ``total`` y ``fecha``, o el error de cada uno."""
    lector = _Lector()
    lector.leer("unidades", _unidades, escrita.unidades)
    lector.leer(
        "total", _monto, escrita.total, cero=False, vacio="Escribe cuánto pagaste, con impuesto."
    )
    lector.leer("fecha", _fecha, escrita.fecha, hoy)
    v = lector.valores
    if "unidades" in v and "total" in v and por_pieza(v["total"], v["unidades"]) < _CENTAVO:
        lector.mal("total", "No alcanza ni un centavo por pieza: revisa lo que pagaste.")
    return lector.revision()


def revisar_venta(escrita: VentaEscrita, quedan: int, comprada: dt.date, hoy: dt.date) -> Revision:
    """``canal``, ``unidades``, ``precio`` (de cada pieza), ``gastos`` (de todas) y ``fecha``, o el
    error de cada uno. ``quedan`` son las piezas sin vender."""
    lector = _Lector()
    if escrita.canal in {c.value for c in Canal}:
        lector.valores["canal"] = Canal(escrita.canal)
    else:
        lector.errores["canal"] = "Elige dónde la vendiste."
    lector.leer("unidades", _unidades, escrita.unidades)
    if lector.valores.get("unidades", 0) > quedan:
        lector.mal(
            "unidades",
            f"Solo {'queda' if quedan == 1 else 'quedan'} {quedan} sin vender.",
        )
    lector.leer(
        "precio", _monto, escrita.precio, cero=False, vacio="Escribe en cuánto vendiste cada una."
    )
    lector.leer("gastos", _monto, escrita.gastos, cero=True, vacio="Si no pagaste nada, escribe 0.")
    lector.leer("fecha", _fecha, escrita.fecha, hoy)
    if "fecha" in lector.valores and lector.valores["fecha"] < comprada:
        lector.mal("fecha", "Es antes de la compra.")
    return lector.revision()
