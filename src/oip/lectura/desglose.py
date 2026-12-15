"""Desglose de costos y del margen en el Detalle (CMP-40; DEC-340; mapa §3 punto 6).

Hoy solo se guardan los totales (``purchase_cost``, ``selling_cost`` y los márgenes de cada
canal). Guardar las partes cambiaría el motor y pediría una migración, así que el desglose se
**recalcula al leer** (DEC-340): se deserializa el ``input_snapshot`` de la evaluación (el mismo
camino que ``oip evaluacion recalcular``) y se llaman las funciones públicas de
``oip.evaluacion.canales`` (``costo_compra``, ``comision_amazon``, ``envio_amazon``,
``costo_entrega``); ninguna fórmula se repite aquí.

Un desglose que **no cuadra** con lo guardado no se muestra (R-C2): cada bloque sale solo si sus
partes suman exactamente el total guardado (comparación de ``Decimal`` por valor; ``31.25`` es
igual a ``31.2500``). El margen de cada canal usa solo cifras guardadas y la resta únicamente
comprueba que cuadran; nunca se muestra un monto que no esté guardado o que no salga del motor.
Las partes en cero (envío hacia mí, recogida, otros costos de venta) se omiten.

No redondea ni usa punto flotante: los textos salen de ``Monto.de`` (design.md §8).
``desglose`` nunca levanta: una entrada ilegible da ``None`` sin registrar su contenido.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from oip.catalogos import Canal, Resultado
from oip.evaluacion.canales import (
    comision_amazon,
    costo_compra,
    costo_entrega,
    envio_amazon,
)
from oip.evaluacion.contexto import ContextoEvaluacion, ErrorSerializacion
from oip.lectura.formato import Codigo, Monto
from oip.lectura.modelos import CanalLeido, DetalleEvaluacion

__all__ = ["Desglose", "DesgloseCanal", "DesgloseCosto", "MargenCanal", "Parte", "desglose"]


@dataclass(frozen=True, slots=True)
class Parte:
    """Un concepto del desglose y su monto."""

    concepto: str
    monto: Monto


@dataclass(frozen=True, slots=True)
class DesgloseCosto:
    """Partes de un costo y su total guardado (las partes suman exactamente el total)."""

    partes: tuple[Parte, ...]
    total: Monto


@dataclass(frozen=True, slots=True)
class MargenCanal:
    """Cifras guardadas del margen de un canal, que cuadran: precio de venta − costo de venta −
    costo de compra = margen neto; − devoluciones − castigo = margen ajustado."""

    precio_venta: Monto
    costo_venta: Monto
    costo_compra: Monto
    margen_neto: Monto
    devoluciones: Monto
    castigo: Monto
    margen_ajustado: Monto


@dataclass(frozen=True, slots=True)
class DesgloseCanal:
    """Desglose de un canal: su costo de venta y su margen (cada uno, si cuadra)."""

    canal: Codigo
    costo_venta: DesgloseCosto | None
    margen: MargenCanal | None


@dataclass(frozen=True, slots=True)
class Desglose:
    """Desglose del Detalle: el costo de compra y los canales que cuadran."""

    compra: DesgloseCosto | None
    canales: tuple[DesgloseCanal, ...]


def desglose(entrada: Mapping[str, Any] | None, detalle: DetalleEvaluacion) -> Desglose | None:
    """El desglose de ``detalle`` recalculado con su ``entrada`` (el ``input_snapshot``), o
    ``None`` si no hay entrada, si es un rechazo de validación, si la entrada no se puede leer
    o si nada cuadra con lo guardado. Nunca levanta."""
    if entrada is None or detalle.resultado.codigo == Resultado.RECHAZADA_VALIDACION.value:
        return None
    try:
        contexto = ContextoEvaluacion.desde_json(json.dumps(entrada))
        return _desglose(contexto, detalle)
    except (ErrorSerializacion, ValueError, TypeError, KeyError, AttributeError):
        # R-C2: sin desglose, solo los totales; el contenido de la entrada no se registra.
        return None


def _desglose(contexto: ContextoEvaluacion, detalle: DetalleEvaluacion) -> Desglose | None:
    cfg = contexto.configuracion.contenido
    compra = _compra(contexto, detalle)
    canales: list[DesgloseCanal] = []
    for canal in detalle.canales:
        costo_venta: DesgloseCosto | None = None
        if canal.canal.codigo == Canal.AMAZON.value:
            costo_venta = _venta_amazon(contexto, canal)
        elif canal.canal.codigo == Canal.LOCAL.value and canal.costo_venta is not None:
            costo_venta = _cuadra(
                (("Entrega", costo_entrega(cfg.local_sale.transport)),), canal.costo_venta
            )
        margen = _margen(canal, detalle.costo_compra)
        if costo_venta is not None or margen is not None:
            canales.append(DesgloseCanal(canal.canal, costo_venta, margen))
    if compra is None and not canales:
        return None
    return Desglose(compra=compra, canales=tuple(canales))


def _cuadra(partes: tuple[tuple[str, Decimal], ...], total: Monto | None) -> DesgloseCosto | None:
    """El desglose si las partes suman exactamente el total guardado; si no, ``None``."""
    if total is None or sum((v for _, v in partes), Decimal(0)) != total.valor:
        return None
    return DesgloseCosto(
        partes=tuple(Parte(concepto, Monto.de(valor)) for concepto, valor in partes),
        total=total,
    )


def _compra(contexto: ContextoEvaluacion, detalle: DetalleEvaluacion) -> DesgloseCosto | None:
    costo = costo_compra(contexto.oferta.observacion, contexto.configuracion.contenido)
    if costo is None or detalle.costo_compra is None:
        return None
    partes = [("Precio", costo.precio), ("Impuesto", costo.impuesto)]
    if costo.envio_hacia_mi != 0:
        partes.append(("Envío hacia mí", costo.envio_hacia_mi))
    if costo.recogida != 0:
        partes.append(("Recogida", costo.recogida))
    if costo.total != detalle.costo_compra.valor:
        return None
    return _cuadra(tuple(partes), detalle.costo_compra)


def _venta_amazon(contexto: ContextoEvaluacion, canal: CanalLeido) -> DesgloseCosto | None:
    if canal.precio_venta is None or canal.costo_venta is None:
        return None
    cfg = contexto.configuracion.contenido
    ob = contexto.oferta.observacion
    categoria = cfg.categories.get(ob.category)
    if categoria is None or categoria.commission is None:
        return None
    envio = envio_amazon(ob, cfg.shipping, gtins=contexto.oferta.gtins_producto)
    if envio is None:
        return None
    partes = [
        ("Comisión", comision_amazon(canal.precio_venta.valor, categoria.commission)),
        ("Envío", envio.envio),
        ("Empaque", envio.empaque),
    ]
    if cfg.amazon.other_selling_costs != 0:
        partes.append(("Otros costos de venta", cfg.amazon.other_selling_costs))
    return _cuadra(tuple(partes), canal.costo_venta)


def _margen(canal: CanalLeido, costo_compra_guardado: Monto | None) -> MargenCanal | None:
    """Solo cifras guardadas y solo si cuadran exactamente (la resta únicamente comprueba)."""
    cifras = (
        canal.precio_venta,
        canal.costo_venta,
        costo_compra_guardado,
        canal.margen_neto,
        canal.devoluciones,
        canal.castigo,
        canal.margen_ajustado,
    )
    if any(c is None for c in cifras):
        return None
    pv, cv, cc, neto, dev, castigo, ajustado = cifras  # type: ignore[misc]
    if pv.valor - cv.valor - cc.valor != neto.valor:
        return None
    if neto.valor - dev.valor - castigo.valor != ajustado.valor:
        return None
    return MargenCanal(pv, cv, cc, neto, dev, castigo, ajustado)
