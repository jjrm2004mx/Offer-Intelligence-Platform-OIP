"""Compras y ventas de la lectura (CMP-103; DEC-370; T85).

Lo comparten los dos adaptadores de ``ConsultasLectura``: cada uno lee sus filas vigentes a ``al``
(TAB-33 y TAB-34) y las evaluaciones con que se comparan, y aquí se arman los modelos. Las cuentas
son de ``oip.registros.compras``. Sin reloj, sin I/O y sin red.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from oip.catalogos import Canal
from oip.lectura.formato import Codigo, Momento, Monto
from oip.lectura.modelos import (
    CanalLeido,
    CompraLeida,
    Compras,
    FilaEvaluacion,
    RenglonDeVenta,
    VentaLeida,
)
from oip.registros.compras import Calculado, comparar, por_pieza, repartir_costo

__all__ = ["armar_compras", "calculado_en"]

Fila = Mapping[str, Any]
_CERO = Decimal(0)


def _valor(monto: Monto | None) -> Decimal:
    return _CERO if monto is None else monto.valor


def calculado_en(oferta: FilaEvaluacion | None, canal: Canal) -> Calculado | None:
    """Lo que la evaluación calculó por pieza en ``canal``; ``None`` si no lo calculó completo."""
    if oferta is None or oferta.costo_compra is None:
        return None
    c: CanalLeido | None = oferta.amazon if canal is Canal.AMAZON else oferta.local
    if c is None or c.precio_venta is None or c.costo_venta is None or c.margen_ajustado is None:
        return None
    return Calculado(
        precio_venta=c.precio_venta.valor,
        costo_venta=c.costo_venta.valor,
        costo_compra=oferta.costo_compra.valor,
        reserva=_valor(c.devoluciones) + _valor(c.castigo),
        ganancia=c.margen_ajustado.valor,
    )


def _venta(
    f: Fila,
    costo: Decimal,
    compra: Fila,
    oferta: FilaEvaluacion | None,
    momento: Callable[[datetime], Momento],
) -> VentaLeida:
    canal = Canal(f["channel"])
    renglones = comparar(
        f["units"], f["unit_price"], costo, f["selling_costs"], calculado_en(oferta, canal)
    )
    ganancia = renglones[-1]
    elegido = None if oferta is None else oferta.canal_elegido
    return VentaLeida(
        id=f["id"],
        canal=Codigo.de(canal),
        canal_distinto=elegido is not None and elegido.codigo != canal.value,
        unidades=f["units"],
        precio=Monto.de(f["unit_price"]),
        gastos=Monto.de(f["selling_costs"]),
        costo=Monto.de(costo),
        vendida=f["sold_on"],
        dias=(f["sold_on"] - compra["purchased_on"]).days,
        ganancia=Monto.de(ganancia.real),
        calculada=None if ganancia.calculado is None else Monto.de(ganancia.calculado),
        diferencia=None
        if ganancia.calculado is None
        else Monto.de(ganancia.real - ganancia.calculado),
        renglones=tuple(
            RenglonDeVenta(
                r.concepto,
                None if r.calculado is None else Monto.de(r.calculado),
                Monto.de(r.real),
            )
            for r in renglones
        ),
        registrada=momento(f["recorded_at"]),
    )


def _suma(montos: Iterable[Monto | None]) -> Decimal:
    return sum((m.valor for m in montos if m is not None), _CERO)


def _compra(
    f: Fila,
    ventas: list[Fila],
    oferta: FilaEvaluacion | None,
    momento: Callable[[datetime], Momento],
) -> CompraLeida:
    ventas = sorted(ventas, key=lambda v: (v["sold_on"], v["recorded_at"], v["id"]))
    costos, invertido = repartir_costo(f["total_paid"], f["units"], [v["units"] for v in ventas])
    leidas = tuple(
        _venta(v, costo, f, oferta, momento) for v, costo in zip(ventas, costos, strict=True)
    )
    comparables = [v.diferencia for v in leidas if v.diferencia is not None]
    return CompraLeida(
        id=f["id"],
        evaluacion=f["evaluation_id"],
        oferta=oferta,
        unidades=f["units"],
        quedan=f["units"] - sum(v.unidades for v in leidas),
        total=Monto.de(f["total_paid"]),
        por_pieza=Monto.de(por_pieza(f["total_paid"], f["units"])),
        comprada=f["purchased_on"],
        registrada=momento(f["recorded_at"]),
        invertido=Monto.de(invertido),
        ventas=leidas,
        ganancia=Monto.de(_suma(v.ganancia for v in leidas)) if leidas else None,
        diferencia=Monto.de(_suma(comparables)) if comparables else None,
    )


def armar_compras(
    compras: Iterable[Fila],
    ventas: Iterable[Fila],
    ofertas: Mapping[UUID, FilaEvaluacion],
    momento: Callable[[datetime], Momento],
) -> Compras:
    """Las filas vigentes como ``Compras``. ``ofertas`` son las evaluaciones de las compras."""
    por_compra: dict[UUID, list[Fila]] = defaultdict(list)
    for v in ventas:
        por_compra[v["purchase_id"]].append(v)
    filas = sorted(
        compras, key=lambda f: (f["purchased_on"], f["recorded_at"], f["id"]), reverse=True
    )
    leidas = tuple(
        _compra(f, por_compra[f["id"]], ofertas.get(f["evaluation_id"]), momento) for f in filas
    )
    todas = [v for c in leidas for v in c.ventas]
    diferencias = [v.diferencia.valor for v in todas if v.diferencia is not None]
    return Compras(
        compras=leidas,
        sin_vender=sum(c.quedan for c in leidas),
        invertido=Monto.de(_suma(c.invertido for c in leidas)),
        ventas=len(todas),
        ganancia=Monto.de(_suma(v.ganancia for v in todas)),
        comparables=len(diferencias),
        calculada=Monto.de(_suma(v.calculada for v in todas)),
        diferencia=Monto.de(sum(diferencias, _CERO)),
        cumplieron=sum(1 for d in diferencias if d >= 0),
    )
