"""Un archivo nuevo no borra en silencio lo que Jesús cambió en el tablero (CMP-97; DEC-361).

``oip config cargar`` sigue siendo el camino de lo que no está en Configuración: qué comercios se
consultan, su ritmo, el chat de Telegram. Pero el archivo también trae los valores del tablero,
casi siempre más viejos, y al cargarlo los pisaría sin que nadie lo notara.

``revisar`` dice cuáles se perderían. ``conservar`` carga el archivo y encima deja una versión con
los valores del tablero: lo que Jesús cambió desde el último archivo gana; todo lo demás es del
archivo.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from oip.configurable.cambios import Cambio, comparar, rutas_distintas
from oip.configurable.edicion import fuera_de_orden
from oip.configurable.impacto import mueve_la_evaluacion
from oip.configurable.recalculo import falta_recalcular
from oip.configuracion import (
    Configuracion,
    ConfiguracionVersionada,
    ErrorConfiguracion,
    configuracion_de_datos,
    datos_de_configuracion,
)
from oip.persistencia.configurable import (
    ORIGEN_TABLERO,
    CambioNuevo,
    RepositorioCambios,
    nombre_de_version,
)
from oip.persistencia.repositorios import Repositorio, VersionConfiguracion

__all__ = ["AUTOR_DE_ARCHIVO", "Choque", "conservar", "revisar", "unir"]

#: Quién queda como autor de la versión que junta un archivo con los valores del tablero.
AUTOR_DE_ARCHIVO = "oip config cargar"

_VERSIONES = 10_000
_NO_ESTA = object()


@dataclass(frozen=True, slots=True)
class Choque:
    """El archivo trae otros valores que los del tablero. ``original`` es el último archivo antes
    de esos cambios; en ``cambios``, ``antes`` es lo del tablero y ``despues`` lo del archivo."""

    activa: VersionConfiguracion
    original: VersionConfiguracion
    cambios: tuple[Cambio, ...]


def _se_tocan(una: str, otra: str) -> bool:
    """La misma ruta, o una dentro de la otra (un renglón y uno de sus valores)."""
    return una == otra or una.startswith(f"{otra}.") or otra.startswith(f"{una}.")


def revisar(
    repositorio: RepositorioCambios, archivo: ConfiguracionVersionada, instante: datetime
) -> Choque | None:
    """Lo que se perdería al cargar ``archivo`` a ``instante``; ``None`` si nada: la versión activa
    no es del tablero, el archivo ya estaba registrado (cargarlo no lo reactiva, DEC-299) o trae
    los mismos valores."""
    activa = repositorio.activa(instante)
    if activa is None or activa.configuracion.origen != ORIGEN_TABLERO:
        return None
    if any(v.sha256 == archivo.sha256 for v in repositorio.historial(instante, _VERSIONES)):
        return None
    id_ = activa.id
    while (cambio := repositorio.cambio(id_)) is not None:
        id_ = cambio.base
    original = repositorio.version(id_)
    if original is None or original.id == activa.id:
        return None
    contenido = activa.configuracion.contenido
    del_tablero = [c.clave for c in comparar(original.configuracion.contenido, contenido)]
    perdidos = tuple(
        cambio
        for cambio in comparar(contenido, archivo.contenido)
        if any(_se_tocan(cambio.clave, clave) for clave in del_tablero)
    )
    return Choque(activa, original, perdidos) if perdidos else None


def _iguales(a: Any, b: Any) -> bool:
    """Un opcional ausente es igual a uno en nulo."""
    return a == b or all(v is None or v is _NO_ESTA for v in (a, b))


def _juntar(original: Any, tablero: Any, archivo: Any) -> Any:
    if _iguales(original, tablero):
        return archivo
    if not all(isinstance(v, Mapping) for v in (original, tablero, archivo)):
        return tablero
    juntos = {
        clave: _juntar(*(v.get(clave, _NO_ESTA) for v in (original, tablero, archivo)))
        for clave in dict.fromkeys((*archivo, *tablero))
    }
    return {clave: valor for clave, valor in juntos.items() if valor is not _NO_ESTA}


def unir(
    original: Configuracion, tablero: Configuracion, archivo: Configuracion, version: str
) -> ConfiguracionVersionada:
    """El archivo con lo que el tablero cambió desde ``original``. ``ErrorConfiguracion`` si juntos
    no son una configuración válida o se cruzan dos valores que van en orden."""
    datos = _juntar(*(datos_de_configuracion(c) for c in (original, tablero, archivo)))
    juntas = configuracion_de_datos({**datos, "version": version}, ORIGEN_TABLERO)
    ya_estaban = fuera_de_orden(archivo)
    cruzados = [m for m in fuera_de_orden(juntas.contenido) if m not in ya_estaban]
    if cruzados:
        raise ErrorConfiguracion(cruzados)
    return juntas


def conservar(
    choque: Choque,
    archivo: ConfiguracionVersionada,
    instante: datetime,
    *,
    versiones: Repositorio,
    cambios: RepositorioCambios,
) -> VersionConfiguracion:
    """Carga ``archivo`` y deja activa otra versión con los valores del tablero. Si no se pueden
    juntar (``ErrorConfiguracion``), no carga nada."""
    del_tablero = choque.activa.configuracion.contenido
    partes = (choque.original.configuracion.contenido, del_tablero, archivo.contenido)
    dia = instante.astimezone(ZoneInfo(archivo.contenido.general.timezone)).date()
    rutas = rutas_distintas(del_tablero, unir(*partes, "x").contenido)
    recalcula = mueve_la_evaluacion(rutas) or falta_recalcular(cambios, choque.activa.id)
    base, _ = versiones.guardar_version_configuracion(archivo, cargada_en=instante)
    juntas = unir(*partes, nombre_de_version(dia, base.id))
    cambio = CambioNuevo(
        base=base.id,
        autor=AUTOR_DE_ARCHIVO,
        nota=f"Se cargó {archivo.version} y se conservaron los valores del tablero",
        recalcula=recalcula,
    )
    return cambios.guardar(juntas, cambio, instante)
