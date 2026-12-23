"""La configuración como la guardó el código de cada día (DEC-363; TAB-01, CTR-06).

``fixtures/configuracion_guardada/`` trae una muestra por cada forma que ha tenido la de producción:
el JSON que escribió ``a_json`` en el commit de ese día, sin el chat ni el equipo de Jesús y con una
sucursal, dos productos y una cotización sintéticos donde estaba vacía. Cuando la forma cambia se
agrega su muestra; las que hay no se tocan, porque así quedó en la base.

``fixtures/entrada_guardada.json`` es una evaluación completa (``input_snapshot``) del primer día en
producción, 2026-12-04, con todos los datos de la observación y de las capturas, sintéticos.
"""

from __future__ import annotations

import json
import types
import typing
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from oip.configuracion import Configuracion
from oip.evaluacion._canonico import ErrorSerializacion, desde_json
from oip.evaluacion._tipos import (
    campos_modelo,
    campos_que_pueden_faltar,
    elemento_de_tupla,
    es_mapa,
    es_union,
    tipo_y_origen,
)

_FIXTURES = Path(__file__).parent / "fixtures"

#: ``{versión: el JSON guardado}``, de la más vieja a la más nueva.
MUESTRAS = {
    p.stem: p.read_text("utf-8")
    for p in sorted((_FIXTURES / "configuracion_guardada").glob("*.json"))
}
ENTRADA = (_FIXTURES / "entrada_guardada.json").read_text("utf-8")


def se_lee(dato: Any, tipo: Any = Configuracion) -> bool:
    try:
        desde_json(json.dumps(dato), tipo)
    except ErrorSerializacion:
        return False
    return True


def parametros(
    dato: Any, tipo: Any = Configuracion, ruta: str = ""
) -> Iterator[tuple[str, dict[str, Any], str, bool]]:
    """Cada parámetro de una configuración guardada: su ruta (``*`` en el lugar de la clave de una
    tabla o de un renglón), la sección que lo trae, su nombre y si puede faltar."""
    tipo, origen = tipo_y_origen(tipo)
    if es_union(origen):
        for miembro in typing.get_args(tipo):
            if dato is not None and miembro is not types.NoneType and se_lee(dato, miembro):
                yield from parametros(dato, miembro, ruta)
    elif origen is tuple:
        for elemento in dato:
            yield from parametros(elemento, elemento_de_tupla(tipo), f"{ruta}.*")
    elif es_mapa(origen):
        for elemento in dato.values():
            yield from parametros(elemento, typing.get_args(tipo)[1], f"{ruta}.*")
    elif isinstance(tipo, type) and issubclass(tipo, BaseModel):
        for _, nombre, anotacion in campos_modelo(tipo):
            if nombre in dato:
                completa = f"{ruta}.{nombre}" if ruta else nombre
                yield completa, dato, nombre, nombre in campos_que_pueden_faltar(tipo)
                yield from parametros(dato[nombre], anotacion, completa)


def esquema(muestra: str) -> str:
    return str(json.loads(MUESTRAS[muestra])["schemaVersion"])


@cache
def forma(muestra: str) -> frozenset[str]:
    """Las rutas de los parámetros que existían ese día."""
    return frozenset(ruta for ruta, *_ in parametros(json.loads(MUESTRAS[muestra])))


def como_ese_dia(contenido: dict[str, Any], muestra: str) -> None:
    """Quita de una configuración guardada hoy los parámetros que ese día no existían."""
    for ruta, seccion, nombre, _ in list(parametros(contenido)):
        if ruta not in forma(muestra):
            seccion.pop(nombre, None)
    contenido["schemaVersion"] = esquema(muestra)
