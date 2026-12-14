"""Viajes: costo, ganancia y rutas (CMP-44, CMP-45). Funciones puras, sin reloj ni I/O."""

from oip.viajes.confianza import ConfianzaDelViaje, confianza_del_viaje
from oip.viajes.costos import (
    SucursalViaje,
    costo_viaje,
    ganancia_viaje,
    horas_viaje,
    km_viaje,
    zona,
)
from oip.viajes.reconsulta import ReConsulta, ReConsultaSinParteA, ResultadoReConsulta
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
    "ConfianzaDelViaje",
    "EstadoDeViaje",
    "MotivoNoIr",
    "PlanDeViajes",
    "ReConsulta",
    "ReConsultaSinParteA",
    "Recomendacion",
    "ResultadoReConsulta",
    "SucursalViaje",
    "Viaje",
    "armar_viajes",
    "confianza_del_viaje",
    "costo_viaje",
    "ganancia_viaje",
    "horas_viaje",
    "km_viaje",
    "llamar",
    "zona",
]
