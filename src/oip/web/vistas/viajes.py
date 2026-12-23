"""Pantallas Viajes y Tiendas (T60; CMP-56; design.md §4 y §5; CTR-19).

Viajes: los viajes ``IR`` con su desglose (guía §6, "Desglose de cifras" para el viaje de
RN-008) y las oportunidades en espera. Tiendas: los avisos de tienda abiertos (precios distintos
y "registra la distancia", C14) y cada tienda con su zona, su historial y su confianza (T53). Solo
lectura: nada aquí escribe ni calcula; las cifras salen ya formateadas de la lectura.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.lectura import textos
from oip.web.api import _SOLO_AL
from oip.web.barras import cascada_de_viaje
from oip.web.vistas._comun import _consultas, _Formulario, _pantalla, _responder

router = APIRouter()


def _tiendas(consultas: Any, al: datetime) -> tuple[Any, ...]:
    """Las tiendas; ninguna con la configuración del esquema "1", que no trae distancias ni
    historial (CTR-16)."""
    try:
        return consultas.tiendas(al)
    except ValueError:
        return ()


def _con_distancia(consultas: Any, al: datetime) -> bool:
    """Si alguna tienda tiene su distancia: sin ninguna no se puede armar un viaje."""
    return any(not t.sin_distancia for t in _tiendas(consultas, al))


@router.get("/viajes", include_in_schema=False)
@_pantalla
def viajes(solicitud: Request) -> Response:
    p = _Formulario(solicitud, _SOLO_AL)
    al = p.al(solicitud)
    consultas = _consultas(solicitud)
    dato = consultas.viajes(al)
    return _responder(
        solicitud,
        "viajes.html",
        activa="viajes",
        viajes=[{"v": v, "barras": cascada_de_viaje(v)} for v in dato.viajes],
        sin_distancias=not dato.viajes and not _con_distancia(consultas, al),
        en_espera=dato.en_espera,
        sin_viajes=textos.SIN_VIAJES,
        sin_esperas=textos.SIN_ESPERAS,
        no_se_pudo_confirmar=textos.NO_SE_PUDO_CONFIRMAR,
    )


@router.get("/tiendas", include_in_schema=False)
@_pantalla
def tiendas(solicitud: Request) -> Response:
    p = _Formulario(solicitud, _SOLO_AL)
    al = p.al(solicitud)
    consultas = _consultas(solicitud)
    avisos = consultas.avisos_de_tienda(al)
    lista = _tiendas(consultas, al)
    return _responder(
        solicitud,
        "tiendas.html",
        activa="tiendas",
        avisos=avisos,
        tiendas=lista,
        sin_avisos=textos.SIN_AVISOS_DE_TIENDA,
        sin_tiendas=textos.SIN_TIENDAS,
    )
