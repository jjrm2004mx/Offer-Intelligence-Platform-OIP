"""Confianza del viaje (CMP-47; RN-007 §4.1 y §11; design.md §5; DEC-345 9 y 16).

Parte de ``confianza_disponibilidad`` (parte B, sin cambiarla) con el dato más nuevo, la baja
por el historial de la tienda y la subida a Alta por una llamada confirmada. Puro: el instante
llega como parámetro; sin reloj, sin I/O y sin red.
"""

from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from datetime import datetime

from oip.catalogos import Confianza
from oip.configuracion import Configuracion
from oip.entradas.contrato import Disponibilidad, Observacion
from oip.evaluacion.identificacion import confianza_disponibilidad, es_tienda_fisica
from oip.registros.historial import Visita, ajustar_por_historial, confirmada_por_llamada
from oip.viajes.reconsulta import ResultadoReConsulta

__all__ = ["ConfianzaDelViaje", "confianza_del_viaje"]


@dataclass(frozen=True)
class ConfianzaDelViaje:
    """``confianza`` es ``None`` cuando la RN no la da (p. ej. un particular).
    ``no_se_pudo_confirmar`` marca que la última re-consulta falló (RN-007 §11)."""

    confianza: Confianza | None
    no_se_pudo_confirmar: bool = False


def _con_reconsulta(observacion: Observacion, r: ResultadoReConsulta) -> Observacion:
    """La misma oferta con el dato de disponibilidad de la re-consulta."""
    cambios: dict[str, object] = {
        "availability": Disponibilidad(state=r.estado, quantity=r.cantidad),
        "extracted_at": r.extraida_en,
    }
    if r.es_liquidacion is not None:
        cambios["is_clearance"] = r.es_liquidacion
    if r.modo_compra is not None:
        cambios["purchase_mode"] = r.modo_compra
    return observacion.model_copy(update=cambios)


def confianza_del_viaje(
    observacion: Observacion,
    reconsulta: ResultadoReConsulta | None,
    visitas: Iterable[Visita],
    instante: datetime,
    configuracion: Configuracion,
    *,
    producto: Hashable | None = None,
    evaluacion: Hashable | None = None,
) -> ConfianzaDelViaje:
    """Confianza del viaje a ``instante``.

    1. Dato: el más nuevo entre la observación y la re-consulta exitosa.
    2. Base: ``confianza_disponibilidad`` con ``levels.confidence``.
    3. Historial: en tienda física, baja un nivel (``ajustar_por_historial``).
    4. Llamada confirmada vigente: Alta.

    Una re-consulta fallida no cambia la confianza y deja ``no_se_pudo_confirmar``.
    """
    if configuracion.records is None or configuracion.trips is None:
        raise ValueError("la configuración debe ser la del esquema 2 (trips y records)")
    visitas = tuple(visitas)
    dato = observacion
    fallo = reconsulta is not None and not reconsulta.ok
    if reconsulta is not None and reconsulta.ok and reconsulta.extraida_en >= dato.extracted_at:
        dato = _con_reconsulta(observacion, reconsulta)

    tienda = observacion.store_code
    if tienda is not None and confirmada_por_llamada(
        visitas, tienda, producto, instante, configuracion.trips, evaluacion
    ):
        return ConfianzaDelViaje(Confianza.ALTA, fallo)

    confianza = confianza_disponibilidad(dato, instante, configuracion.levels.confidence)
    if tienda is not None and es_tienda_fisica(dato):
        confianza = ajustar_por_historial(confianza, visitas, configuracion.records, tienda)
    return ConfianzaDelViaje(confianza, fallo)
