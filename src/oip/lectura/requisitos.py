"""Qué se pide y qué tiene la oferta, en el Detalle (CMP-87; DEC-360).

- ``requisitos``: los mínimos de cada nivel (RN-009 §4.3).
- ``avance_del_historial``: los precios guardados que hacen falta para el precio habitual (RN-002,
  PAR-08).

Los mínimos salen de la configuración **con la que se evaluó** (la del ``input_snapshot``), no de
la vigente: así el Detalle explica lo guardado aunque los valores hayan cambiado después (DEC-361).
La comparación y qué precios cuentan son los del motor (``cumple_umbral``, ``minimo_por_unidad`` y
``diarias_del_habitual``); aquí no se repite ninguna regla ni se vuelve a asignar el nivel.

Ninguna levanta: una entrada ilegible da ``None`` sin registrar su contenido.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from oip.catalogos import Motivo, Nivel, Resultado
from oip.evaluacion.contexto import ContextoEvaluacion, ErrorSerializacion
from oip.evaluacion.referencias import dia_evaluado, diarias_del_habitual, observaciones_diarias
from oip.evaluacion.rentabilidad import cumple_umbral, minimo_por_unidad
from oip.lectura.formato import Codigo, Monto, Porcentaje
from oip.lectura.modelos import CanalLeido, DetalleEvaluacion

__all__ = [
    "AvanceDelHistorial",
    "RequisitoNivel",
    "Requisitos",
    "avance_del_historial",
    "requisitos",
]


@dataclass(frozen=True, slots=True)
class RequisitoNivel:
    """Los dos mínimos de un nivel y si la oferta los cumple."""

    nivel: Codigo
    descuento: Porcentaje
    margen: Porcentaje
    cumple_descuento: bool
    cumple_margen: bool


@dataclass(frozen=True, slots=True)
class Requisitos:
    """Lo que tiene la oferta en ``canal`` y lo que pide cada nivel, de mayor a menor."""

    canal: Codigo
    descuento: Porcentaje
    margen: Porcentaje
    niveles: tuple[RequisitoNivel, ...]
    ganancia: Monto
    minimo: Monto
    cumple_minimo: bool


@dataclass(frozen=True, slots=True)
class AvanceDelHistorial:
    """Los precios de días anteriores con que contó la evaluación, y en cuántos días distintos,
    contra los que se piden para saber el precio habitual."""

    precios: int
    precios_minimos: int
    dias: int
    dias_minimos: int


def _contexto(entrada: Mapping[str, Any]) -> ContextoEvaluacion | None:
    try:
        return ContextoEvaluacion.desde_json(json.dumps(entrada))
    except (ErrorSerializacion, ValueError, TypeError, KeyError, AttributeError):
        return None


def avance_del_historial(
    entrada: Mapping[str, Any] | None, detalle: DetalleEvaluacion
) -> AvanceDelHistorial | None:
    """Cuánto lleva una oferta ``SIN HISTORIAL SUFICIENTE``, o ``None`` si no es su caso o si no
    hay entrada legible."""
    le_falta = Motivo.SIN_HISTORIAL_SUFICIENTE.value in {m.codigo for m in detalle.motivos}
    contexto = _contexto(entrada) if le_falta and entrada is not None else None
    if contexto is None:
        return None
    pide = contexto.configuracion.contenido.price_reference
    diarias = diarias_del_habitual(observaciones_diarias(contexto), dia_evaluado(contexto), pide)
    return AvanceDelHistorial(
        precios=len(diarias),
        precios_minimos=pide.sufficient_history_observations,
        dias=len({d.dia for d in diarias}),
        dias_minimos=pide.sufficient_history_days,
    )


def requisitos(entrada: Mapping[str, Any] | None, detalle: DetalleEvaluacion) -> Requisitos | None:
    """Los requisitos de nivel de ``detalle``, o ``None`` si la oferta no llegó a compararse
    con ellos (sin descuento real o sin margen en ningún canal) o si no hay entrada legible."""
    if entrada is None or detalle.resultado.codigo == Resultado.RECHAZADA_VALIDACION.value:
        return None
    canal, descuento = _canal(detalle), detalle.descuento_real
    if canal is None or descuento is None or detalle.costo_compra is None:
        return None
    ganancia, margen = canal.margen_ajustado, canal.margen_ajustado_pct
    if ganancia is None or margen is None:
        return None
    contexto = _contexto(entrada)
    if contexto is None:
        return None
    niveles = contexto.configuracion.contenido.levels
    minimo = minimo_por_unidad(detalle.costo_compra.valor, niveles.min_per_unit)
    filas = []
    for nivel in Nivel:
        umbral = niveles.thresholds[nivel]
        cumple_descuento, cumple_margen = cumple_umbral(descuento.valor, margen.valor, umbral)
        filas.append(
            RequisitoNivel(
                nivel=Codigo.de(nivel),
                descuento=Porcentaje.de(Decimal(umbral.min_real_discount_pct)),
                margen=Porcentaje.de(Decimal(umbral.min_adjusted_margin_pct)),
                cumple_descuento=cumple_descuento,
                cumple_margen=cumple_margen,
            )
        )
    return Requisitos(
        canal=canal.canal,
        descuento=descuento,
        margen=margen,
        niveles=tuple(filas),
        ganancia=ganancia,
        minimo=Monto.de(minimo),
        cumple_minimo=not ganancia.valor < minimo,  # como nivel_calculado (RN-009 §4.2)
    )


def _canal(detalle: DetalleEvaluacion) -> CanalLeido | None:
    """El canal del nivel, el elegido o, si no hay, el que más deja por cada dólar."""
    con_margen = [
        c
        for c in detalle.canales
        if c.margen_ajustado is not None and c.margen_ajustado_pct is not None
    ]
    for codigo in (detalle.canal_del_nivel, detalle.canal_elegido):
        for canal in con_margen:
            if codigo is not None and canal.canal.codigo == codigo.codigo:
                return canal
    return max(
        con_margen,
        key=lambda c: c.margen_ajustado_pct.valor if c.margen_ajustado_pct else Decimal(0),
        default=None,
    )
