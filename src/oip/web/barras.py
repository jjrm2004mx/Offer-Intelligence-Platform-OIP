"""Barras del Detalle y de Viajes (CMP-86; DEC-360): la cascada del margen y la del viaje, y la
comparación de precios.

Funciones puras, sin HTML: dan a la plantilla, por renglón, el concepto, la cifra ya formateada y el
lugar de su barra en porcentaje del ancho. No calculan montos: usan las cifras guardadas que entrega
la lectura (``Monto``) y solo las pasan a geometría con ``Decimal``.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from oip.lectura.desglose import MargenCanal
from oip.lectura.formato import Monto
from oip.lectura.modelos import DetalleEvaluacion, ViajeLeido

__all__ = ["Barra", "cascada", "cascada_de_viaje", "comparacion_de_precios"]

FOCO, RESTA, GANANCIA, PERDIDA = "es-foco", "es-resta", "es-ganancia", "es-perdida"
_CIEN = Decimal(100)


@dataclass(frozen=True, slots=True)
class Barra:
    """Un renglón: ``x`` y ``ancho`` son porcentajes del ancho disponible (``12.50%``)."""

    concepto: str
    cifra: str
    clase: str
    x: str
    ancho: str


@dataclass(frozen=True, slots=True)
class _Escala:
    """Del monto a su lugar: ``base`` es 0 % del ancho y ``tope``, 100 %."""

    base: Decimal
    tope: Decimal

    def barra(self, concepto: str, cifra: str, clase: str, desde: Decimal, hasta: Decimal) -> Barra:
        largo = self.tope - self.base
        if largo <= 0:
            return Barra(concepto, cifra, clase, "0%", "0%")
        inicio = (min(desde, hasta) - self.base) * _CIEN / largo
        ancho = abs(hasta - desde) * _CIEN / largo
        return Barra(concepto, cifra, clase, f"{inicio:.2f}%", f"{ancho:.2f}%")


def _cascada(
    inicio: tuple[str, Monto], restas: list[tuple[str, Monto]], final: tuple[str, Monto]
) -> tuple[Barra, ...]:
    """Cada resta empieza donde terminó la anterior; una pérdida baja de cero."""
    queda = final[1].valor
    cortes = [inicio[1].valor]
    for _, monto in restas:
        cortes.append(cortes[-1] - monto.valor)
    cero = Decimal(0)
    barra = _Escala(min(cero, queda, *cortes), max(cortes)).barra
    return (
        barra(inicio[0], inicio[1].texto, FOCO, cero, cortes[0]),
        *(
            barra(nombre, monto.texto, RESTA, antes, despues)
            for (nombre, monto), antes, despues in zip(restas, cortes, cortes[1:], strict=False)
        ),
        barra(final[0], final[1].texto, GANANCIA if queda >= 0 else PERDIDA, cero, queda),
    )


def cascada(margen: MargenCanal) -> tuple[Barra, ...]:
    """Del precio de venta a lo que queda por unidad. Una devolución o un castigo en cero no
    ocupa renglón."""
    restas = [
        ("− Costos de venta", margen.costo_venta),
        ("− Costo de compra", margen.costo_compra),
    ]
    restas += [
        (nombre, monto)
        for nombre, monto in (
            ("− Devoluciones", margen.devoluciones),
            ("− Castigo por baja", margen.castigo),
        )
        if monto.valor != 0
    ]
    return _cascada(
        ("Se vende en", margen.precio_venta), restas, ("= Ganas por unidad", margen.margen_ajustado)
    )


def cascada_de_viaje(viaje: ViajeLeido) -> tuple[Barra, ...]:
    """De lo que dejan las ofertas de un viaje a lo que queda después de ir por ellas."""
    return _cascada(
        ("Dejan las ofertas", viaje.ganancia_oportunidades),
        [("− Costo del viaje", viaje.costo)],
        ("= Te queda", viaje.ganancia),
    )


def _referencias(d: DetalleEvaluacion) -> Iterable[tuple[str, Monto | None]]:
    yield "Precio “antes”", d.antes
    r = d.referencias
    if r is not None:
        yield "Precio habitual", r.precio_habitual
        yield "Precio de mercado hoy", r.precio_mercado_hoy
        yield "MSRP (solo informa)", r.msrp
        yield "Mínimo de 60 días en Amazon", r.minimo_60_dias_amazon
        yield "Precio de venta en Amazon", r.precio_venta_amazon
        yield "Valor de referencia de usados", r.valor_referencia_usados


def comparacion_de_precios(d: DetalleEvaluacion) -> tuple[Barra, ...]:
    """El precio de la oferta contra cada referencia que tiene la evaluación, de menor a mayor;
    vacía si no hay precio o no hay contra qué compararlo."""
    otras = [(nombre, monto) for nombre, monto in _referencias(d) if monto is not None]
    if d.precio is None or not otras:
        return ()
    filas = [("Precio de oferta", d.precio, FOCO), *((n, m, "") for n, m in otras)]
    filas.sort(key=lambda f: f[1].valor)
    cero = Decimal(0)
    barra = _Escala(cero, filas[-1][1].valor).barra
    return tuple(barra(n, m.texto, clase, cero, m.valor) for n, m, clase in filas)
