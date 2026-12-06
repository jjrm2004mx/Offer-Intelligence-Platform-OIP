"""Viajes: costo, ganancia y rutas (CMP-44, CMP-45). Funciones puras, sin reloj ni I/O."""

from oip.viajes.costos import (
    SucursalViaje,
    costo_viaje,
    ganancia_viaje,
    horas_viaje,
    km_viaje,
    zona,
)
from oip.viajes.rutas import (
    Candidata,
    EstadoDeViaje,
    MotivoNoIr,
    PlanDeViajes,
    Recomendacion,
    Viaje,
    armar_viajes,
    llamar,
)

__all__ = [
    "Candidata",
    "EstadoDeViaje",
    "MotivoNoIr",
    "PlanDeViajes",
    "Recomendacion",
    "SucursalViaje",
    "Viaje",
    "armar_viajes",
    "costo_viaje",
    "ganancia_viaje",
    "horas_viaje",
    "km_viaje",
    "llamar",
    "zona",
]
