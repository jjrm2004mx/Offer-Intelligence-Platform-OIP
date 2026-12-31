"""Pantalla Cómo funciona (DEC-387): diagramas generales de los comercios, de Descubiertos,
Artículos y Oportunidades, y del papel de SerpApi. Solo texto y estructura fija; no lee la base
ni consulta nada.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import Response

from oip.web.vistas._comun import _pantalla, _responder

router = APIRouter()


@router.get("/ayuda", include_in_schema=False)
@_pantalla
def ayuda(solicitud: Request) -> Response:
    return _responder(solicitud, "ayuda.html", activa="ayuda")
