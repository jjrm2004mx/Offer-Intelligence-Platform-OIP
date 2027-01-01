"""Pantallas del tablero (CMP-38; design.md §10): Inicio (DEC-360), Comercios en pausa
(DEC-375), Oportunidades, Detalle "cómo
se evaluó", Artículos, Viajes y Tiendas (T60), Descubiertos (T77), Solicitudes (T74), Compras y
ventas (T85), Revisión manual, Cargas y Configuración (DEC-361).

Cada pantalla vive en su módulo; aquí se juntan sus rutas en un solo ``router``.
"""

from __future__ import annotations

from fastapi import APIRouter

from oip.lectura import textos
from oip.web.hoja_de_estilos import BUSQUEDA_JS, HOJA_DE_ESTILOS
from oip.web.vistas import (
    articulos,
    ayuda,
    cargas,
    compras,
    configuracion,
    descubiertos,
    detalle,
    inicio,
    locales,
    oportunidades,
    pausas,
    revision,
    solicitudes,
    viajes,
)
from oip.web.vistas._comun import (
    _ENTORNO,
    avance,
    clase_de,
    en_horas_y_minutos,
    icono_de,
    texto_de,
    tiempo_de,
)

__all__ = ["router"]

router = APIRouter()
for modulo in (
    ayuda,
    inicio,
    pausas,
    oportunidades,
    detalle,
    articulos,
    locales,
    viajes,
    descubiertos,
    solicitudes,
    compras,
    revision,
    cargas,
    configuracion,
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
    t=texto_de,
    clase=clase_de,
    icono_de=icono_de,
    avance=avance,
    tiempo=tiempo_de,
    minutos=en_horas_y_minutos,
    ausente=textos.AUSENTE,
    hoja_de_estilos=HOJA_DE_ESTILOS,
    busqueda_js=BUSQUEDA_JS,
)
