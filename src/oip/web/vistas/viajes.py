"""Pantallas Viajes, Tiendas y Descubiertos (T60; T77, DEC-355; CMP-56; design.md §4 y §5; CTR-19).

Viajes: los viajes ``IR`` con su desglose (guía §6, "Desglose de cifras" para el viaje de
RN-008) y las oportunidades en espera. Tiendas: los avisos de tienda abiertos (precios distintos
y "registra la distancia", C14) y cada tienda con su zona, su historial y su confianza (T53). Solo
lectura: nada aquí escribe ni calcula; las cifras salen ya formateadas de la lectura.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.lectura import textos
from oip.web.api import _SOLO_AL
from oip.web.vistas._comun import _consultas, _Formulario, _pantalla, _responder

router = APIRouter()


@router.get("/viajes", include_in_schema=False)
@_pantalla
def viajes(solicitud: Request) -> Response:
    p = _Formulario(solicitud, _SOLO_AL)
    al = p.al(solicitud)
    dato = _consultas(solicitud).viajes(al)
    return _responder(
        solicitud,
        "viajes.html",
        activa="viajes",
        viajes=dato.viajes,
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
    try:
        lista = consultas.tiendas(al)
    except ValueError:
        # Con la configuración del esquema "1" no hay distancias ni historial (CTR-16).
        lista = ()
    return _responder(
        solicitud,
        "tiendas.html",
        activa="tiendas",
        avisos=avisos,
        tiendas=lista,
        sin_avisos=textos.SIN_AVISOS_DE_TIENDA,
        sin_tiendas=textos.SIN_TIENDAS,
    )


@router.get("/descubiertos", include_in_schema=False)
@_pantalla
def descubiertos(solicitud: Request) -> Response:
    """El catálogo de descubiertos (TAB-29; DEC-355, T77): lo que la fuente externa vio en las
    páginas de ofertas, con el descuento anunciado y en qué va su seguimiento."""
    p = _Formulario(solicitud, _SOLO_AL)
    al = p.al(solicitud)
    return _responder(
        solicitud,
        "descubiertos.html",
        activa="descubiertos",
        descubiertos=_consultas(solicitud).descubiertos(al),
        sin_descubiertos=textos.SIN_DESCUBIERTOS,
        ausente=textos.AUSENTE,
    )
