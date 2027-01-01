"""Las pantallas Solicitudes y su detalle (T74; d-busqueda-articulo design.md §2 CMP-79), en un
solo lugar.

Las dos implementaciones de ``ConsultasLectura`` leen las filas de TAB-30 ``client_search``
iniciadas a ``al`` o antes, las de TAB-31 ``client_search_option`` de esas búsquedas, la
solicitud de la parte B (``client_request``, con el alias: el tablero es para Jesús) y, de cada
observación, su título y su producto (marca, modelo y código de barras), y las arman aquí. Nada se
calcula: los montos y porcentajes son los guardados por el servicio de búsqueda (T73).

Orden de la lista: de la búsqueda más nueva (número mayor) a la más vieja; el tope se queda con
las más nuevas.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable, Iterable, Mapping
from decimal import Decimal
from typing import Any
from uuid import UUID

from oip.busqueda.modelos import AVISO_REPETIR, MarcaOpcion, MotivoOpcion
from oip.lectura import textos
from oip.lectura.filtros import FiltroSolicitudes
from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje
from oip.lectura.modelos import (
    ComercioSinOpciones,
    DetalleSolicitud,
    FilaSolicitud,
    OpcionLeida,
)

__all__ = [
    "COLUMNAS_SOLICITUD",
    "MAX_SOLICITUDES",
    "armar_detalle",
    "armar_filas",
    "cumple",
    "observaciones_de",
]

#: Tope de filas de la lista (las búsquedas más nuevas salen primero).
MAX_SOLICITUDES = 500
#: Lo que se lee de ``client_request`` (MIG-0012 da a ``oip_lector`` solo estas columnas).
COLUMNAS_SOLICITUD = (
    "id",
    "client_alias",
    "quantity",
    "accepted_conditions",
    "modality",
    "postal_code",
)

Fila = Mapping[str, Any]
_Momento = Callable[[dt.datetime], Momento]


def cumple(busqueda: Fila, filtro: FiltroSolicitudes, al: dt.datetime) -> bool:
    """La búsqueda entra en la lista: iniciada a ``al`` o antes y dentro de los filtros."""
    inicio = busqueda["started_at"]
    return (
        inicio <= al
        and (filtro.desde is None or inicio >= filtro.desde)
        and (filtro.hasta is None or inicio <= filtro.hasta)
        and (not filtro.estados or busqueda["state"] in filtro.estados)
    )


def observaciones_de(opciones: Iterable[Fila]) -> set[UUID]:
    """Los ``observation_id`` de las opciones (para leer su producto y su título)."""
    return {UUID(str(i)) for o in opciones for i in o["observation_ids"]}


def _titulo(opciones: Iterable[Fila], observadas: Mapping[UUID, Fila]) -> str | None:
    """El título del comercio en la primera opción que se puede leer (DEC-360)."""
    ids = (UUID(str(i)) for o in opciones for i in o["observation_ids"])
    return next((observadas[i]["title"] for i in ids if i in observadas), None)


def _codigo(mapa: Mapping[str, str], codigo: str) -> Codigo:
    return Codigo(codigo, mapa.get(codigo, codigo))


def _monto(valor: Decimal | None) -> Monto | None:
    return None if valor is None else Monto.de(valor)


def _momento(momento: _Momento, valor: dt.datetime | None) -> Momento | None:
    return None if valor is None else momento(valor)


def _estado(busqueda: Fila) -> Codigo:
    return _codigo(textos.ESTADO_BUSQUEDA, busqueda["state"])


def _resultado(busqueda: Fila) -> Codigo | None:
    valor = busqueda["outcome"]
    return None if valor is None else _codigo(textos.RESULTADO_BUSQUEDA, valor)


def _donde(opcion: Fila) -> str:
    sucursal = opcion["store_code"] or textos.EN_LINEA
    return f"{textos.comercio(opcion['chain'])} · {sucursal}"


def armar_filas(
    busquedas: Iterable[Fila],
    solicitudes: Mapping[UUID, Fila],
    recomendadas: Mapping[int, Fila],
    observadas: Mapping[UUID, Fila],
    momento: _Momento,
) -> tuple[FilaSolicitud, ...]:
    """Una fila por búsqueda (ya filtradas), de la más nueva a la más vieja. ``recomendadas``:
    número de la búsqueda → su opción recomendada (TAB-31); ``observadas``: ``observation_id`` →
    ``product_id`` y ``title`` de sus observaciones."""
    ordenadas = sorted(busquedas, key=lambda b: -b["id"])[:MAX_SOLICITUDES]
    salida = []
    for b in ordenadas:
        solicitud = solicitudes.get(b["client_request_id"])
        recomendada = recomendadas.get(b["id"])
        salida.append(
            FilaSolicitud(
                numero=b["id"],
                alias=textos.AUSENTE if solicitud is None else solicitud["client_alias"],
                articulos=tuple(b["items"]),
                fecha=momento(b["started_at"]),
                estado=_estado(b),
                resultado=_resultado(b),
                recomendada=None if recomendada is None else _donde(recomendada),
                total=None if recomendada is None else Monto.de(recomendada["total"]),
                terminada=_momento(momento, b["finished_at"]),
                titulo=None if recomendada is None else _titulo((recomendada,), observadas),
            )
        )
    return tuple(salida)


def _marcas(opcion: Fila, cantidad: int | None) -> tuple[str, ...]:
    salida = []
    for marca in opcion["marks"]:
        if marca == MarcaOpcion.CONFIRMAR_PIEZAS.value:
            salida.append(f"confirmar {cantidad} piezas" if cantidad else "confirmar las piezas")
        elif marca == MarcaOpcion.CONFIRMAR_MODELO.value:
            salida.append("confirmar el modelo")
        else:  # pragma: no cover - el CHECK de TAB-31 no deja otra
            salida.append(str(marca))
    return tuple(salida)


def _opcion(
    f: Fila, cantidad: int | None, observadas: Mapping[UUID, Fila], momento: _Momento
) -> OpcionLeida:
    observaciones = tuple(UUID(str(i)) for i in f["observation_ids"])
    observada: Fila = next((observadas[o] for o in observaciones if o in observadas), {})
    motivo = None
    if f["reason"] is not None:
        motivo = MotivoOpcion(f["reason"]).texto(f["available_quantity"])
    return OpcionLeida(
        posicion=f["position"],
        grupo=f["option_group"],
        recomendada=f["recommended"],
        item=f["item"],
        comercio=Codigo.de_comercio(f["retailer"]),
        cadena=Codigo.de_comercio(f["chain"]),
        sucursal=f["store_code"],
        vendedor=_codigo(textos.VENDEDOR, f["seller"]),
        estado=_codigo(textos.CONDICION, f["condition"]),
        modo_compra=_codigo(textos.MODO_COMPRA, f["purchase_mode"]),
        precio=Monto.de(f["price"]),
        envio=Monto.de(f["shipping"]),
        piezas=f["pieces"],
        disponibles=f["available_quantity"],
        total=Monto.de(f["total"]),
        impuesto=Monto.de(f["tax_estimate"]),
        disponibilidad=Codigo.de(f["availability"]),
        confianza=None if f["confidence"] is None else Codigo.de(f["confidence"]),
        calidad=None if f["price_quality"] is None else Codigo.de(f["price_quality"]),
        consultada=momento(f["extracted_at"]),
        url=f["url"],
        motivo=motivo,
        marcas=_marcas(f, cantidad),
        ahorro=_monto(f["savings"]),
        ahorro_pct=None if f["savings_pct"] is None else Porcentaje.de(f["savings_pct"]),
        viaje=_monto(f["trip_cost"]),
        entrega=_monto(f["delivery_cost"]),
        observaciones=observaciones,
        articulo=observada.get("product_id"),
        titulo=observada.get("title"),
        marca=observada.get("brand"),
        modelo=observada.get("model"),
        gtin=observada.get("gtin"),
    )


def _tasa(tasa: Decimal) -> Porcentaje:
    """La tasa de impuesto tal como está en la configuración (``7.75 %``): es un parámetro,
    no un porcentaje calculado, y redondeada a 1 decimal diría otra tasa."""
    return Porcentaje(valor=tasa, texto=f"{format(tasa.normalize(), 'f')} %")


def _comercios(valor: Any) -> dict[str, str]:
    if valor is None:
        return {}
    return dict(json.loads(valor) if isinstance(valor, str) else valor)


def armar_detalle(
    busqueda: Fila,
    solicitud: Fila | None,
    opciones: Iterable[Fila],
    observadas: Mapping[UUID, Fila],
    momento: _Momento,
) -> DetalleSolicitud:
    """El detalle de una búsqueda con sus opciones (TAB-31) y la solicitud (``None`` si ya no
    se puede leer: sale sin alias)."""
    from oip.busqueda.modelos import EstadoComercio

    cantidad = None if solicitud is None else solicitud["quantity"]
    ordenadas = sorted(opciones, key=lambda o: o["position"])
    leidas = [_opcion(f, cantidad, observadas, momento) for f in ordenadas]
    disponibles = tuple(o for o in leidas if o.grupo == "DISPONIBLE")
    otras = tuple(o for o in leidas if o.grupo == "OTRA")
    par = tuple(o for o in leidas if o.grupo == "PAR")
    con_opciones = {o.comercio.codigo for o in leidas}
    sin_opciones = tuple(
        ComercioSinOpciones(
            Codigo.de_comercio(c),
            EstadoComercio(e).texto,
            tope_diario=EstadoComercio(e) is EstadoComercio.TOPE_DIARIO,
        )
        for c, e in sorted(_comercios(busqueda["retailer_states"]).items())
        if c not in con_opciones
    )
    recomendada = disponibles[0] if disponibles else None
    viaje = None if recomendada is None else recomendada.viaje
    entrega = None if recomendada is None else recomendada.entrega
    costos = None
    if viaje is not None and entrega is not None:
        costos = Monto.de(viaje.valor + entrega.valor)
    sugerida = busqueda["suggested_modality"]
    tasa = busqueda["tax_rate_pct"]
    return DetalleSolicitud(
        numero=busqueda["id"],
        alias=textos.AUSENTE if solicitud is None else solicitud["client_alias"],
        articulos=tuple(busqueda["items"]),
        cantidad=1 if cantidad is None else cantidad,
        estados_aceptados=()
        if solicitud is None
        else tuple(_codigo(textos.CONDICION, c) for c in solicitud["accepted_conditions"]),
        modalidad=_codigo(textos.MODALIDAD, solicitud["modality"])
        if solicitud is not None
        else Codigo(textos.AUSENTE, textos.AUSENTE),
        modalidad_sugerida=None if sugerida is None else _codigo(textos.MODALIDAD, sugerida),
        codigo_postal=None if solicitud is None else solicitud["postal_code"],
        estado=_estado(busqueda),
        resultado=_resultado(busqueda),
        aviso=AVISO_REPETIR if busqueda["outcome"] == "SIN_DISPONIBLES" else None,
        iniciada=momento(busqueda["started_at"]),
        terminada=_momento(momento, busqueda["finished_at"]),
        tasa_impuesto=None if tasa is None else _tasa(tasa),
        disponibles=disponibles,
        otras=otras,
        par=par,
        sin_opciones=sin_opciones,
        ahorro=None if recomendada is None else recomendada.ahorro,
        viaje=viaje,
        entrega=entrega,
        costos=costos,
        # Por elegir todavía no hay un artículo: el título sería el de uno cualquiera (DEC-366).
        titulo=None if busqueda["outcome"] == "POR_ELEGIR" else _titulo(ordenadas, observadas),
    )
