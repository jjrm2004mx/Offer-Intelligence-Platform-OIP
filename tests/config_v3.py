"""Configuración "3" de pruebas (T64, CTR-23): base.yaml + secciones del "2" + acquisition.

SINTÉTICO: no es producción. Ninguna prueba abre la red (DEC-194).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from config_tienda_prueba import con_sucursales_prueba
from oip.configuracion import ConfiguracionVersionada, cargar_configuracion_texto

CONFIG_DIR = Path(__file__).parent / "fixtures" / "config"
BASE = CONFIG_DIR / "base.yaml"
SECCIONES_V2 = CONFIG_DIR / "secciones_v2.yaml"

#: Campos nuevos de cada comercio con el esquema "3" (design.md §8).
CAMPOS_COMERCIO = {
    "active": False,
    "terms_reviewed_on": None,
    "robots_exception": None,
    "access_mode": "browser",
    "stealth": False,
}

#: acquisition de design.md §8.
ADQUISICION: dict[str, Any] = {
    "phase": 1,
    "authorized_host": None,
    "rate": {"per_minute": 6, "delay_s": [10, 15], "concurrent": 1,
             "timeout_s": {"http": 30, "browser": 60}},
    "cache_hours": {"automatic": 6, "request": 1},
    "retry_minutes": [1, 5, 15],
    "block": {"window_minutes": 60, "min_requests": 10, "max_blocked_pct": 20,
              "steps_hours": [24, 48], "escalation_days": 7,
              "phase1_first_step_until_authorized": True},
    "phase1": {"daily_cap": 300, "hours": "08:00-22:00"},
    "tracking": {"every_hours": 24, "max_listings": 300},
    "amazon": {"every_hours": 6},
    "worker_silence_minutes": 30,
    "recheck_timeout_s": 300,
    "discovery": {"homedepot": {"categories": ["tools", "home_lighting"],
                                "prefilter_min_discount_pct": 40, "urls": {}}},
}  # fmt: skip


def datos_v3() -> dict[str, Any]:
    """Los datos de la configuración "3" de pruebas, como mapa para cambiarlos."""
    texto = con_sucursales_prueba(BASE.read_text(encoding="utf-8"))
    texto = texto.replace('schemaVersion: "1"', 'schemaVersion: "3"', 1)
    datos = yaml.safe_load(texto + SECCIONES_V2.read_text(encoding="utf-8"))
    for comercio in datos["retailers"].values():
        comercio.update(CAMPOS_COMERCIO)
    datos["acquisition"] = yaml.safe_load(yaml.safe_dump(ADQUISICION))
    return datos


def texto(datos: dict[str, Any]) -> str:
    return yaml.safe_dump(datos, allow_unicode=True, sort_keys=False)


def configuracion_v3(**cambios: Any) -> ConfiguracionVersionada:
    """La configuración "3" de pruebas; ``cambios`` usa rutas con ``__`` (``acquisition__phase=2``)
    y ``...`` quita la clave."""
    datos = datos_v3()
    for ruta, valor in cambios.items():
        poner(datos, ruta.split("__"), valor)
    return cargar_configuracion_texto(texto(datos), origen="config_v3")


def poner(datos: dict[str, Any], ruta: list[str], valor: Any) -> None:
    nodo = datos
    *padres, hoja = ruta
    for p in padres:
        nodo = nodo[p]
    if valor is ...:
        del nodo[hoja]
    else:
        nodo[hoja] = valor
