"""Configuración "4" de pruebas (T72, CTR-29): la "3" de pruebas + ``client_search``.

SINTÉTICO: no es producción. Ninguna prueba abre la red (DEC-194).
"""

from __future__ import annotations

from typing import Any

import yaml

from config_v3 import datos_v3, poner, texto
from oip.configuracion import ConfiguracionVersionada, cargar_configuracion_texto

#: client_search de d-busqueda-articulo design.md §6 (porcentajes en puntos).
BUSQUEDA_CLIENTE: dict[str, Any] = {
    "max_age_minutes": 60,
    "default_conditions": ["new"],
    "zones": ["ZONA_1", "ZONA_2"],
    "max_stores_per_retailer": 5,
    "max_candidates": 3,
    "combine": {"max_retailers": 2, "min_savings_pct": 10},
    "response_minutes": 60,
    "default_tax_rate_pct": 7.75,
    "tax_by_postal_code": {},
}


def datos_v4() -> dict[str, Any]:
    """Los datos de la configuración "4" de pruebas, como mapa para cambiarlos."""
    datos = datos_v3()
    datos["schemaVersion"] = "4"
    datos["client_search"] = yaml.safe_load(yaml.safe_dump(BUSQUEDA_CLIENTE))
    return datos


def configuracion_v4(**cambios: Any) -> ConfiguracionVersionada:
    """La configuración "4" de pruebas; ``cambios`` usa rutas con ``__``
    (``client_search__max_candidates=2``) y ``...`` quita la clave."""
    datos = datos_v4()
    for ruta, valor in cambios.items():
        poner(datos, ruta.split("__"), valor)
    return cargar_configuracion_texto(texto(datos), origen="config_v4")
