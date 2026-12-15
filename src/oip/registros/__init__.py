"""Registros de Jesús: historial de tiendas (CMP-46). Funciones puras, sin reloj ni I/O."""

from oip.registros.historial import (
    Visita,
    ajustar_por_historial,
    confirmada_por_llamada,
    conteo_precios_distintos,
    historial_efectivo,
    precios_distintos,
)

__all__ = [
    "Visita",
    "ajustar_por_historial",
    "confirmada_por_llamada",
    "conteo_precios_distintos",
    "historial_efectivo",
    "precios_distintos",
]
