"""Historial de visitas de la tienda (CMP-46; RN-007 §4.1 y §11; S-15; design.md §5).

Funciones puras: las visitas llegan ya convertidas desde ``store_visit`` por quien llama; sin
reloj, sin I/O y sin red.
"""

from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from oip.catalogos import Confianza
from oip.configuracion import Registros, Viajes
from oip.entradas.capturas import ResultadoVisita

__all__ = [
    "Visita",
    "ajustar_por_historial",
    "confirmada_por_llamada",
    "conteo_precios_distintos",
    "historial_efectivo",
    "precios_distintos",
]

_DE_ANAQUEL = (
    ResultadoVisita.FOUND,
    ResultadoVisita.NOT_FOUND,
    ResultadoVisita.DIFFERENT_PRICE,
)
_BAJADA = {Confianza.ALTA: Confianza.MEDIA, Confianza.MEDIA: Confianza.BAJA}
_MICROSEGUNDOS_POR_HORA = 3_600_000_000


@dataclass(frozen=True)
class Visita:
    """Una visita de ``store_visit``. ``id`` desempata visitas del mismo instante."""

    tienda: str
    producto: Hashable
    evaluacion: Hashable | None
    resultado: ResultadoVisita
    visitada_en: datetime
    id: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.visitada_en, datetime) or self.visitada_en.tzinfo is None:
            raise TypeError("visitada_en debe ser un datetime con zona")


def _de_anaquel(visitas: Iterable[Visita], tienda: str | None) -> list[Visita]:
    """Visitas al anaquel (sin llamadas), de la tienda si se da, en orden de ``visitada_en``
    y después ``id``."""
    elegidas = [
        v for v in visitas if v.resultado in _DE_ANAQUEL and (tienda is None or v.tienda == tienda)
    ]
    return sorted(elegidas, key=lambda v: (v.visitada_en, v.id))


def historial_efectivo(
    visitas: Iterable[Visita], records: Registros, tienda: str | None = None
) -> tuple[Visita, ...]:
    """Historial efectivo de la tienda (S-15): las visitas al anaquel en orden; si hay
    ``hits_to_recover`` ``found`` seguidos, empieza después de la última racha completa."""
    historial = _de_anaquel(visitas, tienda)
    racha = records.store_history.hits_to_recover
    corte = 0
    seguidos = 0
    for i, v in enumerate(historial):
        seguidos = seguidos + 1 if v.resultado is ResultadoVisita.FOUND else 0
        if seguidos >= racha:
            corte = i + 1
    return tuple(historial[corte:])


def ajustar_por_historial(
    confianza: Confianza | None,
    visitas: Iterable[Visita],
    records: Registros,
    tienda: str | None = None,
) -> Confianza | None:
    """Baja un nivel si el historial efectivo tiene al menos ``min_visits`` visitas y al menos
    ``failures_to_downgrade`` ``not_found`` entre las últimas ``last_n`` (RN-007 §4.1). Desde
    Baja se queda en Baja."""
    if confianza is None:
        return None
    parametros = records.store_history
    efectivo = historial_efectivo(visitas, records, tienda)
    if len(efectivo) < parametros.min_visits:
        return confianza
    ultimas = efectivo[-parametros.last_n :]
    fallas = sum(1 for v in ultimas if v.resultado is ResultadoVisita.NOT_FOUND)
    if fallas >= parametros.failures_to_downgrade:
        return _BAJADA.get(confianza, confianza)
    return confianza


def precios_distintos(
    visitas: Iterable[Visita], records: Registros, tienda: str | None = None
) -> bool:
    """Aviso de precios distintos (RN-007 §11; C14 a): al menos ``price_mismatch_to_alert``
    ``different_price`` entre las últimas ``last_n`` visitas del historial **completo**."""
    distintos, _ = conteo_precios_distintos(visitas, records, tienda)
    return distintos >= records.store_history.price_mismatch_to_alert


def conteo_precios_distintos(
    visitas: Iterable[Visita], records: Registros, tienda: str | None = None
) -> tuple[int, int]:
    """``(distintas, ultimas)``: cuántas ``different_price`` hay entre las últimas ``last_n``
    visitas del historial completo y cuántas visitas son esas (el texto del aviso de tienda,
    "2 de las últimas 5", T59)."""
    ultimas = _de_anaquel(visitas, tienda)[-records.store_history.last_n :]
    distintos = sum(1 for v in ultimas if v.resultado is ResultadoVisita.DIFFERENT_PRICE)
    return distintos, len(ultimas)


def confirmada_por_llamada(
    visitas: Iterable[Visita],
    tienda: str,
    producto: Hashable | None,
    instante: datetime,
    trips: Viajes,
    evaluacion: Hashable | None = None,
) -> bool:
    """Hay una visita ``confirmed_by_call`` de esa tienda y ese producto (o evaluación) con
    ``visitada_en`` en ``[instante − call_confirmation_hours, instante]`` (RN-007 §4.1)."""
    if not isinstance(instante, datetime) or instante.tzinfo is None:
        raise TypeError("instante debe ser un datetime con zona")
    vigencia = timedelta(microseconds=int(trips.call_confirmation_hours * _MICROSEGUNDOS_POR_HORA))
    desde = instante - vigencia
    for v in visitas:
        if v.resultado is not ResultadoVisita.CONFIRMED_BY_CALL or v.tienda != tienda:
            continue
        del_producto = (producto is not None and v.producto == producto) or (
            evaluacion is not None and v.evaluacion == evaluacion
        )
        if del_producto and desde <= v.visitada_en <= instante:
            return True
    return False
