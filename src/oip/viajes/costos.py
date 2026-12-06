"""Zona, costo y ganancia del viaje (CMP-44; RN-008 §4.1 y §4.2; DEC-344; design.md §4 y §14).

Funciones puras, sin reloj ni I/O. Km y horas son ``Decimal`` sin redondear; cada fórmula de
dinero se redondea **una vez**, al final, con ``oip.dinero.redondear``. Un ``float`` levanta
``TypeError``.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from oip.catalogos import Zona
from oip.configuracion import Sucursal, Traslados, Viajes
from oip.dinero import TipoMonto, redondear

__all__ = [
    "SucursalViaje",
    "costo_viaje",
    "ganancia_viaje",
    "horas_viaje",
    "km_viaje",
    "zona",
]


def _decimal(valor: object, nombre: str) -> Decimal:
    if isinstance(valor, float) or not isinstance(valor, Decimal):
        raise TypeError(f"{nombre} debe ser Decimal, no {type(valor).__name__}")
    return valor


@dataclass(frozen=True)
class SucursalViaje:
    """Distancia de una tienda con la que se arma un viaje (PAR-03, esquema "2")."""

    codigo: str
    garita_km: Decimal
    trip_km: Decimal
    trip_drive_hours: Decimal

    def __post_init__(self) -> None:
        for nombre in ("garita_km", "trip_km", "trip_drive_hours"):
            _decimal(getattr(self, nombre), nombre)

    @classmethod
    def desde_configuracion(cls, codigo: str, sucursal: Sucursal) -> "SucursalViaje | None":
        """La sucursal con distancia, o ``None`` si le falta algún dato (tienda sin distancia)."""
        if (
            sucursal.garita_km is None
            or sucursal.trip_km is None
            or sucursal.trip_drive_hours is None
        ):
            return None
        return cls(codigo, sucursal.garita_km, sucursal.trip_km, sucursal.trip_drive_hours)


def zona(km_garita: Decimal, trips: Viajes) -> Zona:
    """ZONA_1 hasta ``zone1_max_km`` (inclusive), ZONA_2 hasta ``zone2_max_km``, LEJOS si no."""
    km_garita = _decimal(km_garita, "km_garita")
    if km_garita <= trips.zones.zone1_max_km:
        return Zona.ZONA_1
    if km_garita <= trips.zones.zone2_max_km:
        return Zona.ZONA_2
    return Zona.LEJOS


def _exigir_tiendas(tiendas: Sequence[SucursalViaje]) -> None:
    if not tiendas:
        raise ValueError("un viaje necesita al menos una tienda")


def km_viaje(tiendas: Sequence[SucursalViaje], trips: Viajes) -> Decimal:
    """``max(trip_km) + extra_store_km × (tiendas − 1)`` (DEC-344)."""
    _exigir_tiendas(tiendas)
    return max(t.trip_km for t in tiendas) + trips.extra_store_km * (len(tiendas) - 1)


def horas_viaje(tiendas: Sequence[SucursalViaje], trips: Viajes) -> Decimal:
    """Manejo (``max(trip_drive_hours) + extra_store_hours × (tiendas − 1)``) más la espera
    en la garita y ``hours_per_store`` por tienda (DEC-344)."""
    _exigir_tiendas(tiendas)
    manejo = max(t.trip_drive_hours for t in tiendas) + trips.extra_store_hours * (len(tiendas) - 1)
    return manejo + trips.border_wait_hours + trips.hours_per_store * len(tiendas)


def costo_viaje(tiendas: Sequence[SucursalViaje], trips: Viajes, traslados: Traslados) -> Decimal:
    """``km × cost_per_km + horas × hour_value + fixed_costs``, redondeado una vez."""
    km = km_viaje(tiendas, trips)
    horas = horas_viaje(tiendas, trips)
    bruto = km * traslados.cost_per_km + horas * traslados.hour_value + traslados.fixed_costs
    return redondear(TipoMonto.TRASLADO_VIAJE, bruto)


def ganancia_viaje(ganancias: Iterable[Decimal], costo: Decimal) -> Decimal:
    """``Σ total_profit − costo del viaje``, redondeado una vez (puede ser negativa)."""
    total = Decimal(0)
    for ganancia in ganancias:
        total += _decimal(ganancia, "total_profit")
    return redondear(TipoMonto.GANANCIA_TOTAL, total - _decimal(costo, "costo"))
