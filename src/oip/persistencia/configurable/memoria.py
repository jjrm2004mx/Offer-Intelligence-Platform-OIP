"""``RepositorioCambiosMemoria`` (CMP-93; CTR-36): pruebas y desarrollo.

Las versiones y las evaluaciones son las de un ``RepositorioMemoria`` (``base``); aquí solo
viven las filas de TAB-32, con sus mismos ``CHECK``.
"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Iterable, Mapping
from decimal import Decimal
from uuid import UUID

from oip.configuracion import ConfiguracionVersionada
from oip.evaluacion.contexto import ContextoEvaluacion, RegistroEvaluacion
from oip.persistencia import tablas as tablas_b
from oip.persistencia.configurable import _filas
from oip.persistencia.configurable.protocolo import (
    Avance,
    BaseCambiada,
    Cambio,
    CambioNuevo,
    NoSePuedeGuardar,
    OfertaVigente,
    VersionGuardada,
)
from oip.persistencia.configurable.tablas import config_change
from oip.persistencia.repositorios import (
    ErrorDeIntegridad,
    RepositorioMemoria,
    VersionConfiguracion,
)
from oip.persistencia.repositorios._checks import _compilar
from oip.persistencia.repositorios._columnas import Fila, instante_utc
from oip.persistencia.vigente import vigentes_en_memoria

__all__ = ["RepositorioCambiosMemoria"]

_CHECKS = _compilar(config_change)
_UN_MICROSEGUNDO = dt.timedelta(microseconds=1)


def _comprobar(fila: Fila) -> None:
    for nombre, cumple in _CHECKS:
        if cumple(fila) is False:
            raise ErrorDeIntegridad(nombre)


class RepositorioCambiosMemoria:
    """Implementación en memoria de ``RepositorioCambios``."""

    def __init__(self, base: RepositorioMemoria, *, puede_guardar: bool = True) -> None:
        self._base = base
        self._puede_guardar = puede_guardar
        self._cambios: dict[int, Fila] = {}
        self._candado = threading.Lock()

    def __repr__(self) -> str:
        return "RepositorioCambiosMemoria()"

    @property
    def puede_guardar(self) -> bool:
        return self._puede_guardar

    # --- Versiones ------------------------------------------------------------------------

    def activa(self, instante: dt.datetime) -> VersionConfiguracion | None:
        return self._base.version_configuracion_activa(instante)

    def version(self, id_: int) -> VersionConfiguracion | None:
        return self._base.version_configuracion(id_)

    def cambio(self, id_: int) -> Cambio | None:
        fila = self._cambios.get(id_)
        return None if fila is None else _filas.cambio_de_fila(fila)

    def historial(self, instante: dt.datetime, maximo: int) -> tuple[VersionGuardada, ...]:
        limite = instante_utc(instante, "instante")
        filas = [f for f in self._base.filas(tablas_b.config_version) if f["loaded_at"] <= limite]
        filas.sort(key=lambda f: (f["loaded_at"], f["id"]), reverse=True)
        return tuple(_filas.version_de_fila(f, self.cambio(f["id"])) for f in filas[:maximo])

    def guardar(
        self, configuracion: ConfiguracionVersionada, cambio: CambioNuevo, ahora: dt.datetime
    ) -> VersionConfiguracion:
        if not self._puede_guardar:
            raise NoSePuedeGuardar
        with self._candado:
            filas = self._base.filas(tablas_b.config_version)
            ultima = max(filas, key=lambda f: (f["loaded_at"], f["id"]), default=None)
            if ultima is None or ultima["id"] != cambio.base:
                raise BaseCambiada
            cargada_en = max(ahora, ultima["loaded_at"] + _UN_MICROSEGUNDO)
            version, nueva = self._base.guardar_version_configuracion(
                configuracion, cargada_en=cargada_en
            )
            if not nueva:
                raise ErrorDeIntegridad("uq_config_version_sha256")
            fila = _filas.fila_cambio(version.id, cambio, cargada_en)
            _comprobar(fila)
            self._cambios[version.id] = fila
            return version

    def anotar_avance(self, id_: int, avance: Avance) -> None:
        with self._candado:
            fila = {**self._cambios[id_], **_filas.fila_avance(avance)}
            _comprobar(fila)
            self._cambios[id_] = fila

    # --- Ofertas --------------------------------------------------------------------------

    def ofertas(self, instante: dt.datetime) -> tuple[OfertaVigente, ...]:
        from oip.persistencia.lectura.memoria import _nombre, _Vista

        vista = _Vista(self._base, instante_utc(instante, "instante"))
        ids = vigentes_en_memoria(vista.evaluaciones, vista.observaciones, instante)
        filas = sorted((vista.por_id[i] for i in ids), key=lambda e: e["id"])
        filas.sort(key=lambda e: e["evaluated_at"], reverse=True)
        filas.sort(key=lambda e: _filas.ORDEN_DE_RESULTADOS[e["result"]])

        def ganancia(e: Fila) -> Decimal | None:
            canal = vista.canal(e, e["chosen_channel"])
            return None if canal is None else canal["total_profit"]

        return tuple(
            _filas.oferta_de_fila(
                e, _nombre(vista.productos[e["product_id"]], vista.oferta(e)), ganancia(e)
            )
            for e in filas
        )

    def contextos(self, ids: Iterable[UUID]) -> Mapping[UUID, ContextoEvaluacion]:
        contextos: dict[UUID, ContextoEvaluacion] = {}
        for id_ in ids:
            with _filas.si_se_puede_leer():
                registro = self._base.leer_evaluacion(id_)
                if isinstance(registro, RegistroEvaluacion):
                    contextos[id_] = registro.entrada
        return contextos
