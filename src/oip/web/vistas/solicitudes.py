"""Pantallas Solicitudes y detalle de una búsqueda (T74; d-busqueda-articulo design.md §2 CMP-79).

La lista da cada búsqueda de un cliente (número, alias, fecha, estado, recomendada y total) con
filtros por fecha y estado; el detalle, las opciones disponibles (la primera es la recomendada),
la opción de juntar piezas si hay, las otras opciones con su motivo, cada comercio sin opciones
con su texto, el ahorro, el impuesto y los costos aparte de "Jesús compra y entrega". Nada se
calcula aquí: las cifras vienen guardadas por el servicio de búsqueda (T73) y ya formateadas
(guía §11). El alias del cliente solo se ve en estas pantallas (design.md §9).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.lectura import textos
from oip.lectura.columnas import COLUMNAS_SOLICITUDES
from oip.lectura.filtros import ESTADOS_BUSQUEDA
from oip.web.api import _P_SOLICITUD, _P_SOLICITUDES, _entero, _existe, filtro_solicitudes
from oip.web.vistas._comun import (
    _consultas,
    _es_fragmento,
    _fecha_de_formulario,
    _Formulario,
    _grupo_de_chips,
    _pantalla,
    _responder,
    _tabla,
    _url,
    enlace_seguro,
)

router = APIRouter()

_RUTA = "/solicitudes"
_RUTA_API = "/api/v1/solicitudes"
_P_PANTALLA = _P_SOLICITUDES - {"formato"}
_VACIO_CON_FILTROS = "Sin búsquedas con estos filtros"
_ESTADOS = tuple(
    (e, textos.ESTADO_BUSQUEDA[e])
    for e in ("BUSCANDO", "PARCIAL", "LISTA")
    if e in ESTADOS_BUSQUEDA
)


def _iso(instante: datetime) -> str:
    """El ``al`` de la página en ISO UTC: el CSV exporta lo mismo que se ve."""
    return instante.astimezone(UTC).isoformat().replace("+00:00", "Z")


@router.get(_RUTA, include_in_schema=False)
@_pantalla
def solicitudes(solicitud: Request) -> Response:
    p = _Formulario(solicitud, _P_PANTALLA)
    zona = solicitud.app.state.zona
    filtro = filtro_solicitudes(
        p, p.instante("desde", zona, fin=False), p.instante("hasta", zona, fin=True)
    )
    al = p.al(solicitud)
    pares: dict[str, list[str]] = {}
    for nombre in ("desde", "hasta"):
        crudo = p.uno(nombre)
        if crudo is not None:
            pares[nombre] = [crudo]
    if filtro.estados:
        pares["estado"] = sorted(filtro.estados)
    al_pedido = p.uno("al")
    extra = {"al": al_pedido} if al_pedido is not None else {}

    filas = _consultas(solicitud).solicitudes(filtro, al)
    hay_filtros = bool(pares)
    tabla = _tabla(
        COLUMNAS_SOLICITUDES,
        filas,
        None,
        _VACIO_CON_FILTROS if hay_filtros else textos.SIN_SOLICITUDES,
        columna_de_orden={},
        numericas=frozenset({"numero", "total"}),
        enlace=lambda fila: f"{_RUTA}/{fila.numero}",
        columna_enlace="numero",
    )
    contexto: dict[str, Any] = {
        "tabla": tabla,
        "cuantas": len(filas),
        "exportar": _url(_RUTA_API, pares, al=_iso(al), formato="csv"),
    }
    if _es_fragmento(solicitud):
        respuesta = _responder(solicitud, "_solicitudes_resultados.html", **contexto)
    else:
        respuesta = _responder(
            solicitud,
            "solicitudes.html",
            activa="solicitudes",
            al=al_pedido or "",
            activos=len(filtro.estados) + sum(1 for n in ("desde", "hasta") if n in pares),
            estados=_grupo_de_chips("estado", "Estado", _ESTADOS, filtro.estados),
            desde=_fecha_de_formulario(pares, "desde"),
            hasta=_fecha_de_formulario(pares, "hasta"),
            limpiar=_url(_RUTA, {}, **extra) if extra else _RUTA,
            **contexto,
        )
    respuesta.headers["Vary"] = "HX-Request, HX-History-Restore-Request"
    return respuesta


@router.get(f"{_RUTA}/{{numero_texto}}", include_in_schema=False)
@_pantalla
def solicitud_detalle(solicitud: Request, numero_texto: str) -> Response:
    p = _Formulario(solicitud, _P_SOLICITUD - {"formato"})
    al = p.al(solicitud)
    detalle = _existe(_consultas(solicitud).solicitud(_entero(numero_texto), al))
    al_pedido = p.uno("al")
    consulta = {"formato": ["csv"], **({"al": [al_pedido]} if al_pedido else {})}
    return _responder(
        solicitud,
        "solicitud.html",
        activa="solicitudes",
        d=detalle,
        enlace=enlace_seguro,
        exportar=_url(f"{_RUTA_API}/{detalle.numero}", consulta),
    )
