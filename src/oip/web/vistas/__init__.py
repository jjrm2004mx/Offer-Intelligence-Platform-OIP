"""Pantallas del tablero (CMP-38; design.md §10): Oportunidades, Detalle "cómo se evaluó",
Artículos, Viajes y Tiendas (T60), Descubiertos (T77), Solicitudes (T74), Revisión manual y
Cargas.

Cada pantalla vive en su módulo; aquí se juntan sus rutas en un solo ``router``.
"""

from __future__ import annotations

from fastapi import APIRouter

from oip.lectura import textos
from oip.web.hoja_de_estilos import HOJA_DE_ESTILOS
from oip.web.vistas import (
    articulos,
    cargas,
    descubiertos,
    detalle,
    oportunidades,
    revision,
    solicitudes,
    viajes,
)
from oip.web.vistas._comun import _ENTORNO, clase_de, texto_de

__all__ = ["router"]

router = APIRouter()
for modulo in (
    oportunidades,
    detalle,
    articulos,
    viajes,
    descubiertos,
    solicitudes,
    revision,
    cargas,
):
    # Una a una (no ``include_router``): ``app.py`` las recorre como ``APIRoute``.
    for ruta in modulo.router.routes:
        router.add_api_route(
            ruta.path,  # type: ignore[attr-defined]
            ruta.endpoint,  # type: ignore[attr-defined]
            methods=sorted(ruta.methods),  # type: ignore[attr-defined]
            include_in_schema=False,
        )

# Las plantillas usan estas funciones por nombre.
_ENTORNO.globals.update(
    t=texto_de, clase=clase_de, ausente=textos.AUSENTE, hoja_de_estilos=HOJA_DE_ESTILOS
)
