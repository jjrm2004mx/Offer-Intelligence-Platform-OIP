"""Lo que hacen las pantallas de Configuración (CMP-94; DEC-361, DEC-362).

``Configurador`` une las piezas de este paquete con ``RepositorioCambios``: propone un cambio sin
guardarlo, mide su impacto, lo guarda como versión nueva, vuelve a los valores de otra versión y
cuenta el historial. No sabe de HTTP ni de plantillas.

Si alguien guardó mientras se editaba, la propuesta lo dice (``movida``) y solo lleva lo que Jesús
tocó: los valores que otra pestaña cambió no se pierden y nada se guarda sin que los vea.
"""

from __future__ import annotations

import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from oip.configurable.cambios import Cambio, comparar, rutas_distintas
from oip.configurable.catalogo import Campo, Coleccion, Grupo, Seccion, Tabla, secciones, valor_en
from oip.configurable.edicion import (
    Edicion,
    Formulario,
    con_los_valores_de,
    editar,
    leido,
    solo_lo_cambiado,
)
from oip.configurable.impacto import Impacto, Simulador, mueve_la_evaluacion
from oip.configurable.recalculo import falta_recalcular
from oip.configuracion import ConfiguracionVersionada, ErrorConfiguracion, datos_de_configuracion
from oip.evaluacion.contexto import ContextoEvaluacion
from oip.persistencia.configurable import (
    ORIGEN_TABLERO,
    CambioNuevo,
    RepositorioCambios,
    VersionGuardada,
    nombre_de_version,
)
from oip.persistencia.configurable import Cambio as CambioGuardado
from oip.persistencia.repositorios import VersionConfiguracion

__all__ = [
    "Configurador",
    "Hallazgo",
    "NoHayCambios",
    "Paso",
    "Propuesta",
    "Regreso",
    "SeccionDesconocida",
    "SinConfiguracion",
    "VersionDesconocida",
    "buscar",
]

_EN_MEMORIA = 64
_MAX_HALLAZGOS = 40


class SinConfiguracion(LookupError):
    """La base todavía no tiene una versión de la configuración."""


class SeccionDesconocida(LookupError):
    """La configuración activa no tiene esa sección."""


class VersionDesconocida(LookupError):
    """No existe esa versión, o es más nueva que el instante."""


class NoHayCambios(ValueError):
    """Los valores son los mismos que ya están guardados."""


@dataclass(frozen=True, slots=True)
class Propuesta:
    """Un cambio de una sección, sin guardar. ``movida`` si la versión activa ya no es la que se
    estaba viendo; ``cambios`` queda vacío si hay errores."""

    activa: VersionConfiguracion
    seccion: Seccion
    edicion: Edicion
    cambios: tuple[Cambio, ...]
    movida: bool


@dataclass(frozen=True, slots=True)
class Regreso:
    """Volver a los valores de ``destino``. ``configuracion`` es ``None`` si esos valores ya no
    se pueden combinar con los que solo cambian por archivo."""

    activa: VersionConfiguracion
    destino: VersionConfiguracion
    configuracion: ConfiguracionVersionada | None
    cambios: tuple[Cambio, ...]


@dataclass(frozen=True, slots=True)
class Paso:
    """Una versión del historial y lo que cambió contra la anterior: ``None`` si es la primera o
    si una de las dos ya no se puede leer."""

    guardada: VersionGuardada
    cambios: tuple[Cambio, ...] | None
    activa: bool


# --- Buscar un valor -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Hallazgo:
    """Un valor que coincide con lo que se buscó."""

    seccion: Seccion
    grupo: Grupo
    campo: Campo
    valor: str


def _llano(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFKD", texto.casefold())
    return "".join(c for c in descompuesto if not unicodedata.combining(c))


def _campos_de(grupo: Grupo) -> list[Campo]:
    campos: list[Campo] = []
    for pieza in grupo.piezas:
        if isinstance(pieza, Campo):
            campos.append(pieza)
        elif isinstance(pieza, Tabla):
            partes = (p for fila in pieza.filas for celda in fila.celdas for p in celda)
            campos += [p for p in partes if isinstance(p, Campo)]
        elif isinstance(pieza, Coleccion):
            campos += [campo for clave in pieza.claves for campo in pieza.campos_de(clave)]
    return campos


def buscar(
    lista: Sequence[Seccion], datos: Mapping[str, Any], texto: str, maximo: int = _MAX_HALLAZGOS
) -> tuple[Hallazgo, ...]:
    """Los valores cuyo nombre, ayuda, grupo o sección lleva todas las palabras de ``texto``, sin
    contar acentos ni mayúsculas. Primero los que las llevan en su nombre."""
    palabras = _llano(texto).split()
    if not palabras:
        return ()
    en_nombre: list[Hallazgo] = []
    en_lo_demas: list[Hallazgo] = []
    for seccion in lista:
        for grupo in seccion.grupos:
            for campo in _campos_de(grupo):
                nombre = _llano(campo.nombre)
                todo = " ".join(
                    (nombre, _llano(campo.ayuda), _llano(grupo.titulo), _llano(seccion.titulo))
                )
                if not all(p in todo for p in palabras):
                    continue
                hallazgo = Hallazgo(
                    seccion, grupo, campo, leido(campo, valor_en(datos, campo.ruta))
                )
                exacto = all(p in nombre for p in palabras)
                (en_nombre if exacto else en_lo_demas).append(hallazgo)
    return tuple((*en_nombre, *en_lo_demas)[:maximo])


# --- Configurador ----------------------------------------------------------------------------


class Configurador:
    """Une el catálogo, la edición y el repositorio. ``al_guardar`` recibe la configuración que
    acaba de quedar activa, para que el tablero la use sin esperar."""

    def __init__(
        self,
        repositorio: RepositorioCambios,
        *,
        simulador: Simulador | None = None,
        al_guardar: Callable[[ConfiguracionVersionada], None] | None = None,
    ) -> None:
        self._repo = repositorio
        self._simulador = simulador or Simulador(repositorio)
        self._al_guardar = al_guardar
        # Una versión guardada no cambia: ni ella ni lo que la separa de otra.
        self._versiones: OrderedDict[int, VersionConfiguracion] = OrderedDict()
        self._diferencias: OrderedDict[tuple[int, int], tuple[Cambio, ...]] = OrderedDict()

    def __repr__(self) -> str:
        return "Configurador()"

    @property
    def puede_guardar(self) -> bool:
        return self._repo.puede_guardar

    # --- Leer -----------------------------------------------------------------------------

    def activa(self, al: datetime) -> VersionConfiguracion:
        version = self._repo.activa(al)
        if version is None:
            raise SinConfiguracion("la base no tiene una configuración activa")
        return version

    def ultimo_cambio(self, al: datetime) -> CambioGuardado | None:
        """El cambio que hizo la versión activa; ``None`` si vino de un archivo."""
        return self._repo.cambio(self.activa(al).id)

    @staticmethod
    def seccion(version: VersionConfiguracion, slug: str) -> Seccion:
        for seccion in secciones(version.configuracion.contenido):
            if seccion.slug == slug:
                return seccion
        raise SeccionDesconocida(slug)

    def buscar(self, version: VersionConfiguracion, texto: str) -> tuple[Hallazgo, ...]:
        contenido = version.configuracion.contenido
        return buscar(secciones(contenido), datos_de_configuracion(contenido), texto)

    def _version(self, id_: int) -> VersionConfiguracion | None:
        """Una versión guardada; ``None`` si no está o si su contenido ya no se puede leer."""
        if id_ not in self._versiones:
            try:
                version = self._repo.version(id_)
            except (ErrorConfiguracion, ValueError):
                return None
            if version is None:
                return None
            self._versiones[id_] = version
            while len(self._versiones) > _EN_MEMORIA:
                self._versiones.popitem(last=False)
        return self._versiones.get(id_)

    def _entre(self, antes: int, despues: int) -> tuple[Cambio, ...] | None:
        clave = (antes, despues)
        if clave not in self._diferencias:
            a, b = self._version(antes), self._version(despues)
            if a is None or b is None:
                return None
            self._diferencias[clave] = comparar(
                a.configuracion.contenido, b.configuracion.contenido
            )
            while len(self._diferencias) > _EN_MEMORIA:
                self._diferencias.popitem(last=False)
        return self._diferencias.get(clave)

    def historial(self, al: datetime, maximo: int) -> tuple[Paso, ...]:
        """Las últimas ``maximo`` versiones, de la más nueva a la más vieja."""
        guardadas = self._repo.historial(al, maximo + 1)
        return tuple(
            Paso(
                guardada,
                self._entre(guardadas[i + 1].id, guardada.id) if i + 1 < len(guardadas) else None,
                activa=i == 0,
            )
            for i, guardada in enumerate(guardadas[:maximo])
        )

    def cambios_de(self, al: datetime) -> tuple[Cambio, ...]:
        """Lo que cambió la versión activa contra la que se estaba viendo al guardarla."""
        guardado = self.ultimo_cambio(al)
        return () if guardado is None else self._entre(guardado.base, guardado.version) or ()

    def contextos(self, ids: Sequence[UUID]) -> Mapping[UUID, ContextoEvaluacion]:
        """Los datos con que se evaluaron esas ofertas; la que no se puede leer no viene."""
        return self._repo.contextos(ids)

    # --- Proponer y medir -----------------------------------------------------------------

    @staticmethod
    def _hoy(activa: VersionConfiguracion, ahora: datetime) -> date:
        return ahora.astimezone(ZoneInfo(activa.configuracion.contenido.general.timezone)).date()

    def _nombre(self, activa: VersionConfiguracion, ahora: datetime) -> str:
        return nombre_de_version(self._hoy(activa, ahora), activa.id)

    def proponer(self, slug: str, vista: int, formulario: Formulario, ahora: datetime) -> Propuesta:
        """Lee lo escrito en una sección. ``vista`` es la versión con la que se pintó la página."""
        activa = self.activa(ahora)
        seccion = self.seccion(activa, slug)
        contenido = activa.configuracion.contenido
        movida = vista != activa.id
        anterior = self._version(vista) if movida else None
        if anterior is not None:
            formulario = solo_lo_cambiado(
                self.seccion(anterior, slug), anterior.configuracion.contenido, formulario
            )
        edicion = editar(
            seccion,
            contenido,
            formulario,
            self._nombre(activa, ahora),
            ORIGEN_TABLERO,
            hoy=self._hoy(activa, ahora),
        )
        nueva = edicion.configuracion
        cambios = () if nueva is None else comparar(contenido, nueva.contenido)
        return Propuesta(activa, seccion, edicion, cambios, movida)

    def regreso(self, id_: int, ahora: datetime) -> Regreso:
        """Qué cambiaría al volver a los valores de la versión ``id_``."""
        activa = self.activa(ahora)
        destino = self._version(id_)
        if destino is None or destino.cargada_en > ahora:
            raise VersionDesconocida(id_)
        contenido = activa.configuracion.contenido
        try:
            nueva = con_los_valores_de(
                destino.configuracion.contenido,
                contenido,
                self._nombre(activa, ahora),
                ORIGEN_TABLERO,
            )
        except ErrorConfiguracion:
            return Regreso(activa, destino, None, ())
        return Regreso(activa, destino, nueva, comparar(contenido, nueva.contenido))

    def impacto(
        self, activa: VersionConfiguracion, nueva: ConfiguracionVersionada, ahora: datetime
    ) -> Impacto | None:
        """Qué pasaría con las ofertas vigentes; ``None`` si los valores que cambian no mueven su
        evaluación."""
        rutas = rutas_distintas(activa.configuracion.contenido, nueva.contenido)
        return self._simulador.medir(nueva, ahora) if mueve_la_evaluacion(rutas) else None

    # --- Guardar --------------------------------------------------------------------------

    def guardar(
        self,
        activa: VersionConfiguracion,
        nueva: ConfiguracionVersionada,
        ahora: datetime,
        *,
        autor: str,
        nota: str | None = None,
        restaurada: int | None = None,
    ) -> VersionConfiguracion:
        """Guarda ``nueva`` si ``activa`` sigue siendo la activa (si no, ``BaseCambiada``).
        ``NoHayCambios`` si los valores son los mismos."""
        rutas = rutas_distintas(activa.configuracion.contenido, nueva.contenido)
        if not rutas:
            raise NoHayCambios("los valores son los mismos")
        cambio = CambioNuevo(
            base=activa.id,
            autor=autor,
            nota=nota,
            restaurada=restaurada,
            recalcula=mueve_la_evaluacion(rutas) or falta_recalcular(self._repo, activa.id),
        )
        version = self._repo.guardar(nueva, cambio, ahora)
        if self._al_guardar is not None:
            self._al_guardar(version.configuracion)
        return version
