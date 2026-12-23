"""Pantallas Solicitudes y detalle de una búsqueda (T74, DEC-360; d-busqueda-articulo design.md
§2 CMP-79).

La lista da cada búsqueda de un cliente (artículo, número, alias, estado, recomendada, total y
fecha) con pestañas por estado y filtro de fechas; el detalle, la recomendada en grande y luego
todas las disponibles, la opción de juntar piezas si hay, las otras opciones con su motivo, cada
comercio sin opciones con su texto, el ahorro, el impuesto y los costos aparte de "Jesús compra y
entrega". Mientras la búsqueda sigue abierta, el detalle se vuelve a pedir solo. Nada se calcula
aquí: las cifras vienen guardadas por el servicio de búsqueda (T73) y ya formateadas (guía §11).
El alias del cliente solo se ve en estas pantallas (design.md §9).
"""

from __future__ import annotations

import dataclasses
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.lectura import textos
from oip.lectura.filtros import ESTADOS_BUSQUEDA
from oip.lectura.modelos import FilaSolicitud
from oip.web.api import _P_SOLICITUD, _P_SOLICITUDES, _entero, _existe, filtro_solicitudes
from oip.web.vistas._comun import (
    _consultas,
    _elegidos,
    _es_fragmento,
    _fecha_de_formulario,
    _Formulario,
    _pantalla,
    _responder,
    _titulos_de,
    _url,
    enlace_seguro,
)

router = APIRouter()

_RUTA = "/solicitudes"
_RUTA_API = "/api/v1/solicitudes"
_P_PANTALLA = _P_SOLICITUDES - {"formato"}
_VACIO_CON_FILTROS = "Sin búsquedas con estos filtros"
_ESTADOS = tuple(
    (e, texto)
    for e, texto in (("LISTA", "Listas"), ("PARCIAL", "Parciales"), ("BUSCANDO", "Buscando"))
    if e in ESTADOS_BUSQUEDA
)
# Una búsqueda en estos estados todavía puede cambiar: su detalle se actualiza solo.
_ABIERTAS = frozenset({"BUSCANDO", "PARCIAL"})
_COLUMNAS = (
    ("articulos", "Artículo", False),
    ("alias", "Cliente", False),
    ("estado", "Estado", False),
    ("recomendada", "Recomendada", False),
    ("total", "Total", True),
    ("fecha", "Pedida", False),
)


def _iso(instante: datetime) -> str:
    """El ``al`` de la página en ISO UTC: el CSV exporta lo mismo que se ve."""
    return instante.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _pestanas(
    todas: tuple[FilaSolicitud, ...],
    elegidos: frozenset[str],
    pares: dict[str, list[str]],
    extra: dict[str, str],
) -> list[dict[str, Any]]:
    """Todas y cada estado, con su cuenta en las fechas elegidas."""
    cuentas = Counter(f.estado.codigo for f in todas)
    base = {k: v for k, v in pares.items() if k != "estado"}
    return [
        {
            "texto": "Todas",
            "href": _url(_RUTA, base, **extra),
            "activa": not elegidos,
            "cuenta": len(todas),
        },
        *(
            {
                "texto": texto,
                "href": _url(_RUTA, {**base, "estado": [codigo]}, **extra),
                "activa": elegidos == {codigo},
                "cuenta": cuentas[codigo],
            }
            for codigo, texto in _ESTADOS
            if cuentas[codigo] or codigo in elegidos
        ),
    ]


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

    # Una sola lectura: las del rango de fechas; el estado se cuenta y se filtra aquí.
    todas = _consultas(solicitud).solicitudes(dataclasses.replace(filtro, estados=frozenset()), al)
    filas = [f for f in todas if not filtro.estados or f.estado.codigo in filtro.estados]
    contexto: dict[str, Any] = {
        "fragmento": _es_fragmento(solicitud),
        "filas": filas,
        "titulos_de_tabla": _titulos_de(_COLUMNAS, None),
        "pestanas": _pestanas(todas, filtro.estados, pares, extra),
        "elegidos": _elegidos(
            _RUTA, pares, [], (("desde", "Desde {}"), ("hasta", "Hasta {}")), **extra
        ),
        "limpiar": _url(_RUTA, {}, **extra) if extra else _RUTA,
        "sin_solicitudes": _VACIO_CON_FILTROS if pares else textos.SIN_SOLICITUDES,
        "hay_filtros": bool(pares),
        "exportar": _url(_RUTA_API, pares, al=_iso(al), formato="csv"),
    }
    if contexto["fragmento"]:
        respuesta = _responder(solicitud, "_solicitudes_resultados.html", **contexto)
    else:
        respuesta = _responder(
            solicitud,
            "solicitudes.html",
            activa="solicitudes",
            al=al_pedido or "",
            estados=sorted(filtro.estados),
            desde=_fecha_de_formulario(pares, "desde"),
            hasta=_fecha_de_formulario(pares, "hasta"),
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
        # Con ``al`` fijo la respuesta sería siempre la misma: solo se actualiza la vigente.
        se_actualiza=detalle.estado.codigo in _ABIERTAS and al_pedido is None,
        exportar=_url(f"{_RUTA_API}/{detalle.numero}", consulta),
    )
