"""Rutas del viaje y recomendación ir / en espera / no ir (CMP-45; RN-008 §4, §11; RN-007 §4.1;
design.md §4; DEC-345 15).

Funciones puras: el instante llega como parámetro ``ahora`` (con zona) y no hay reloj ni I/O.
"""

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from itertools import combinations

from oip.catalogos import Confianza, Zona
from oip.configuracion import Traslados, Viajes
from oip.viajes.costos import (
    SucursalViaje,
    costo_viaje,
    ganancia_viaje,
    horas_viaje,
    km_viaje,
    zona,
)

__all__ = [
    "Candidata",
    "EstadoDeViaje",
    "MotivoNoIr",
    "PlanDeViajes",
    "Recomendacion",
    "Viaje",
    "armar_viajes",
    "llamar",
]


class Recomendacion(StrEnum):
    IR = "IR"
    EN_ESPERA = "EN_ESPERA"
    NO_IR = "NO_IR"


class MotivoNoIr(StrEnum):
    SIN_DISTANCIA = "SIN_DISTANCIA"
    CONFIANZA_BAJA = "CONFIANZA_BAJA"
    ESPERA_VENCIDA = "ESPERA_VENCIDA"


_RANGO = {Confianza.BAJA: 0, Confianza.MEDIA: 1, Confianza.ALTA: 2}


def _exigir_instante(valor: datetime, nombre: str) -> None:
    if not isinstance(valor, datetime) or valor.tzinfo is None:
        raise TypeError(f"{nombre} debe ser un datetime con zona")


@dataclass(frozen=True)
class Candidata:
    """Una oportunidad vigente que podría ir en un viaje.

    ``total_profit`` es el del canal elegido (ya redondeado por la parte B). ``primera_espera``
    es el instante en que quedó en espera por primera vez, o ``None`` si aún no lo estaba.
    """

    evaluacion: Hashable
    publicacion: Hashable
    tienda: str
    total_profit: Decimal
    confianza: Confianza
    is_clearance: bool = False
    primera_espera: datetime | None = None

    def __post_init__(self) -> None:
        if isinstance(self.total_profit, float) or not isinstance(self.total_profit, Decimal):
            raise TypeError("total_profit debe ser Decimal")
        if self.primera_espera is not None:
            _exigir_instante(self.primera_espera, "primera_espera")


@dataclass(frozen=True)
class Viaje:
    """Una ruta que paga: sus tiendas, sus oportunidades y los números del viaje."""

    tiendas: tuple[str, ...]
    candidatas: tuple[Candidata, ...]
    zona: Zona
    km: Decimal
    horas: Decimal
    costo: Decimal
    ganancia: Decimal
    minimo: Decimal

    @property
    def confianza(self) -> Confianza:
        """La más baja entre las oportunidades del viaje."""
        return min((c.confianza for c in self.candidatas), key=_RANGO.__getitem__)


@dataclass(frozen=True)
class EstadoDeViaje:
    """Recomendación de una candidata. ``viaje`` es su índice en ``PlanDeViajes.viajes``
    (solo con ``IR``); ``espera_hasta`` solo con ``EN_ESPERA``; ``motivo`` solo con ``NO_IR``."""

    candidata: Candidata
    recomendacion: Recomendacion
    motivo: MotivoNoIr | None = None
    espera_hasta: datetime | None = None
    viaje: int | None = None


@dataclass(frozen=True)
class PlanDeViajes:
    viajes: tuple[Viaje, ...]
    estados: tuple[EstadoDeViaje, ...]


def llamar(ganancia: Decimal, confianza: Confianza, trips: Viajes) -> bool:
    """RN-007 §4.1: ganancia ≥ ``call.min_profit``, o confianza Media y ganancia ≥
    ``call.min_profit_medium``. Con confianza Baja nunca se llama."""
    if isinstance(ganancia, float) or not isinstance(ganancia, Decimal):
        raise TypeError("ganancia debe ser Decimal")
    if confianza is Confianza.BAJA:
        return False
    if ganancia >= trips.call.min_profit:
        return True
    return confianza is Confianza.MEDIA and ganancia >= trips.call.min_profit_medium


def _armar(
    codigos: tuple[str, ...],
    por_tienda: Mapping[str, list[Candidata]],
    sucursales: Mapping[str, SucursalViaje],
    trips: Viajes,
    traslados: Traslados,
) -> Viaje:
    tiendas = [sucursales[c] for c in codigos]
    candidatas = tuple(c for codigo in codigos for c in por_tienda[codigo])
    costo = costo_viaje(tiendas, trips, traslados)
    lejana = max(tiendas, key=lambda t: t.garita_km)
    zona_viaje = zona(lejana.garita_km, trips)
    return Viaje(
        tiendas=codigos,
        candidatas=candidatas,
        zona=zona_viaje,
        km=km_viaje(tiendas, trips),
        horas=horas_viaje(tiendas, trips),
        costo=costo,
        ganancia=ganancia_viaje((c.total_profit for c in candidatas), costo),
        minimo=trips.zone_min_profit[zona_viaje],
    )


def _mejor_viaje(
    por_tienda: Mapping[str, list[Candidata]],
    sucursales: Mapping[str, SucursalViaje],
    trips: Viajes,
    traslados: Traslados,
) -> Viaje | None:
    ganancia_tienda = {
        t: sum((c.total_profit for c in cs), Decimal(0)) for t, cs in por_tienda.items()
    }
    elegidas = sorted(por_tienda, key=lambda t: (-ganancia_tienda[t], sucursales[t].garita_km, t))[
        : trips.max_candidate_stores
    ]
    elegidas.sort()
    mejor: Viaje | None = None
    mejor_llave: tuple | None = None
    for tamano in range(1, min(trips.max_stores, len(elegidas)) + 1):
        for codigos in combinations(elegidas, tamano):
            viaje = _armar(codigos, por_tienda, sucursales, trips, traslados)
            if viaje.ganancia < viaje.minimo:
                continue
            llave = (
                -viaje.ganancia,
                viaje.km,
                max(sucursales[t].garita_km for t in codigos),
                codigos,
            )
            if mejor_llave is None or llave < mejor_llave:
                mejor, mejor_llave = viaje, llave
    return mejor


def armar_viajes(
    candidatas: Sequence[Candidata],
    sucursales: Mapping[str, SucursalViaje | None],
    trips: Viajes,
    traslados: Traslados,
    ahora: datetime,
) -> PlanDeViajes:
    """Arma las rutas y recomienda ir, en espera o no ir para cada candidata.

    Gana la combinación de hasta ``max_stores`` tiendas con mayor ganancia que alcanza el
    mínimo de su zona más lejana (empate: menos km, menor ``garita_km`` máximo, códigos); se
    repite con las tiendas que quedan. Las demás quedan en espera hasta ``primera_espera`` (o
    ``ahora``, si es la primera vez) más los días de espera; al llegar a ese instante pasan a
    ``NO_IR`` con ``ESPERA_VENCIDA``. Los estados salen en el orden de ``candidatas``.
    """
    _exigir_instante(ahora, "ahora")
    estados: dict[int, EstadoDeViaje] = {}
    por_tienda: dict[str, list[Candidata]] = {}
    indice_de: dict[int, int] = {}
    for i, c in enumerate(candidatas):
        if sucursales.get(c.tienda) is None:
            estados[i] = EstadoDeViaje(c, Recomendacion.NO_IR, MotivoNoIr.SIN_DISTANCIA)
        elif c.confianza is Confianza.BAJA:
            estados[i] = EstadoDeViaje(c, Recomendacion.NO_IR, MotivoNoIr.CONFIANZA_BAJA)
        else:
            por_tienda.setdefault(c.tienda, []).append(c)
            indice_de[id(c)] = i

    disponibles = {t: s for t, s in sucursales.items() if s is not None}
    viajes: list[Viaje] = []
    while por_tienda:
        viaje = _mejor_viaje(por_tienda, disponibles, trips, traslados)
        if viaje is None:
            break
        for c in viaje.candidatas:
            estados[indice_de[id(c)]] = EstadoDeViaje(c, Recomendacion.IR, viaje=len(viajes))
        viajes.append(viaje)
        for codigo in viaje.tiendas:
            del por_tienda[codigo]

    for cs in por_tienda.values():
        for c in cs:
            dias = trips.wait_days.clearance if c.is_clearance else trips.wait_days.normal
            hasta = (c.primera_espera or ahora) + timedelta(days=dias)
            if ahora >= hasta:
                estado = EstadoDeViaje(c, Recomendacion.NO_IR, MotivoNoIr.ESPERA_VENCIDA)
            else:
                estado = EstadoDeViaje(c, Recomendacion.EN_ESPERA, espera_hasta=hasta)
            estados[indice_de[id(c)]] = estado

    return PlanDeViajes(tuple(viajes), tuple(estados[i] for i in range(len(candidatas))))
