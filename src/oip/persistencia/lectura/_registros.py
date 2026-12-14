"""Resultados reales y tiendas de la lectura (T53; design.md §4, §5 y §11; CTR-19).

Lo comparten los dos adaptadores de ``ConsultasLectura``: cada uno lee sus filas
(``opportunity_outcome``, ``store_visit`` y el ``chosen_channel`` de las evaluaciones, todo
hasta ``al``) y aquí se arman los modelos. Las reglas no son nuevas: la zona sale de
``oip.viajes.costos`` y el historial, la baja y los precios distintos de
``oip.registros.historial``. Sin reloj, sin I/O y sin red.
"""

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from oip.catalogos import Canal, Confianza
from oip.configuracion import ConfiguracionVersionada
from oip.entradas.capturas import ResultadoVisita
from oip.lectura.formato import Codigo, Momento, Monto
from oip.lectura.modelos import ResultadoRealLeido, TiendaLeida
from oip.registros.historial import (
    Visita,
    ajustar_por_historial,
    historial_efectivo,
    precios_distintos,
)
from oip.viajes.costos import SucursalViaje, zona

__all__ = ["armar_resultados_reales", "armar_tiendas"]

Fila = Mapping[str, Any]
AMomento = Callable[[datetime], Momento]


def armar_resultados_reales(
    filas: Iterable[Fila], canal_elegido: Mapping[UUID, str | None], momento: AMomento
) -> tuple[ResultadoRealLeido, ...]:
    """Cada ``opportunity_outcome`` (ya filtrado a ``captured_at ≤ al``) con el canal que
    recomendó su evaluación, en orden de ``sold_on`` y después ``id``. ``canal_elegido`` da el
    ``chosen_channel`` de las evaluaciones visibles a ``al``; si la evaluación no está, no hay
    canal recomendado."""
    leidos = []
    for f in sorted(filas, key=lambda f: (f["sold_on"], f["id"])):
        recomendado = canal_elegido.get(f["evaluation_id"])
        leidos.append(
            ResultadoRealLeido(
                id=f["id"],
                evaluacion=f["evaluation_id"],
                canal=Codigo.de(Canal(f["channel"])),
                canal_recomendado=None if recomendado is None else Codigo.de(Canal(recomendado)),
                canal_distinto=recomendado is not None and f["channel"] != recomendado,
                unidades=int(f["units"]),
                precio_compra=Monto.de(f["purchase_price"]),
                precio_venta=Monto.de(f["sale_price"]),
                costos_reales=Monto.de(f["actual_costs"]),
                comprado=f["purchased_on"],
                vendido=f["sold_on"],
                capturado=momento(f["captured_at"]),
            )
        )
    return tuple(leidos)


def _visita(f: Fila) -> Visita:
    return Visita(
        tienda=f["store_code"],
        producto=f["product_id"],
        evaluacion=f["evaluation_id"],
        resultado=ResultadoVisita(f["result"]),
        visitada_en=f["visited_at"],
        id=f["id"].int,
    )


def armar_tiendas(
    filas: Iterable[Fila], config: ConfiguracionVersionada, momento: AMomento
) -> tuple[TiendaLeida, ...]:
    """Cada tienda con visitas (``store_visit`` ya filtrado a ``captured_at`` y
    ``visited_at`` ≤ ``al``) o en PAR-03, en orden de código. Exige la configuración del
    esquema "2" (``records`` y ``trips``); si no, ``ValueError``."""
    contenido = config.contenido
    records, trips = contenido.records, contenido.trips
    if records is None or trips is None:
        raise ValueError("la configuración debe ser la del esquema 2 (trips y records)")
    visitas = [_visita(f) for f in filas]
    codigos = sorted(set(contenido.stores) | {v.tienda for v in visitas})
    tiendas = []
    for codigo in codigos:
        propias = [v for v in visitas if v.tienda == codigo]
        sucursal = contenido.stores.get(codigo)
        distancia = (
            None if sucursal is None else SucursalViaje.desde_configuracion(codigo, sucursal)
        )
        ajustada = ajustar_por_historial(Confianza.ALTA, propias, records)
        ultima = max((v.visitada_en for v in propias), default=None)
        tiendas.append(
            TiendaLeida(
                codigo=codigo,
                comercio=None if sucursal is None else Codigo.de_comercio(sucursal.retailer),
                zona=None if distancia is None else Codigo.de(zona(distancia.garita_km, trips)),
                sin_distancia=distancia is None,
                visitas=len(historial_efectivo(propias, records)),
                confianza_ajustada=Codigo.de(ajustada or Confianza.ALTA),
                precios_distintos=precios_distintos(propias, records),
                ultima_visita=None if ultima is None else momento(ultima),
            )
        )
    return tuple(tiendas)
