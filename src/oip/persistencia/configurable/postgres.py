"""``RepositorioCambiosPostgres`` (CMP-93; CTR-36): TAB-01 y TAB-32 sobre PostgreSQL.

Dos conexiones, cada una con lo mínimo (MIG-0013): ``lector`` (``oip_lector`` en ``oip-web``) abre
solo transacciones de lectura; ``escritor`` (``oip_config``) puede insertar en ``config_version`` y
``config_change`` y nada más. Sin ``escritor`` se lee pero no se guarda. ``oip-ingesta`` usa su
propia conexión para las dos cosas: lee y solo puede actualizar el avance del recálculo.

``guardar`` toma un candado de transacción: dos personas que guardan al mismo tiempo no se pisan;
la segunda recibe ``BaseCambiada``.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import Connection, Engine, Text, and_, case, cast, func, select, text
from sqlalchemy.exc import SQLAlchemyError

from oip.configuracion import ConfiguracionVersionada
from oip.evaluacion.contexto import ContextoEvaluacion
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
    ErrorRepositorio,
    VersionConfiguracion,
    crear_motor,
    url_de_conexion,
)
from oip.persistencia.repositorios._columnas import exigir_tipo, instante_utc
from oip.persistencia.repositorios._filas import configuracion_de_fila, fila_configuracion
from oip.persistencia.repositorios.conexion import traducir_error
from oip.persistencia.repositorios.postgres import _una, _valores
from oip.persistencia.vigente import consulta_vigentes

__all__ = [
    "ARCHIVO_SECRETO_CONFIG",
    "VARIABLE_URL_CONFIG",
    "RepositorioCambiosPostgres",
    "crear_motor_config",
]

#: Variable de entorno con la URL de la base para guardar cambios, **sin** contraseña.
VARIABLE_URL_CONFIG = "OIP_CONFIG_DATABASE_URL"
#: Archivo del ``podman secret`` con la contraseña del rol ``oip_config``.
ARCHIVO_SECRETO_CONFIG = Path("/run/secrets/oip_config_password")

T = TypeVar("T")

_V = tablas_b.config_version
_E = tablas_b.evaluation
_K = tablas_b.evaluation_channel
_P = tablas_b.product
_O = tablas_b.price_observation
_X = config_change
_UN_MICROSEGUNDO = dt.timedelta(microseconds=1)
#: Candado de "guardar la configuración" (el número de MIG-0013 y TAB-32).
_CANDADO = 1332


def crear_motor_config(
    entorno: Mapping[str, str] | None = None, *, archivo_secreto: Path = ARCHIVO_SECRETO_CONFIG
) -> Engine:
    """El motor del rol ``oip_config``, con una sola conexión."""
    url = url_de_conexion(entorno, archivo_secreto=archivo_secreto, variable=VARIABLE_URL_CONFIG)
    return crear_motor(url, conexiones=1)


class RepositorioCambiosPostgres:
    """Implementación de ``RepositorioCambios`` sobre PostgreSQL."""

    def __init__(self, lector: Engine, escritor: Engine | None = None) -> None:
        for nombre, motor in (("lector", lector), ("escritor", escritor)):
            if not isinstance(motor, Engine) and (nombre == "lector" or motor is not None):
                raise TypeError(f"{nombre}: se esperaba un sqlalchemy.Engine")
        self._lector = lector
        self._escritor = escritor
        self._ultima: VersionConfiguracion | None = None

    def __repr__(self) -> str:
        return "RepositorioCambiosPostgres()"  # sin la URL (RNF-8)

    def cerrar(self) -> None:
        for motor in (self._lector, self._escritor):
            if motor is not None:
                motor.dispose()

    @property
    def puede_guardar(self) -> bool:
        return self._escritor is not None

    def _leer(self, funcion: Callable[[Connection], T]) -> T:
        traducido: ErrorRepositorio | None = None
        try:
            with self._lector.begin() as conexion:
                conexion.execute(text("SET TRANSACTION READ ONLY"))
                return funcion(conexion)
        except SQLAlchemyError as error:
            traducido = traducir_error(error)
        raise traducido

    def _escribir(self, funcion: Callable[[Connection], T]) -> T:
        if self._escritor is None:
            raise NoSePuedeGuardar
        traducido: ErrorRepositorio | None = None
        try:
            with self._escritor.begin() as conexion:
                return funcion(conexion)
        except SQLAlchemyError as error:
            traducido = traducir_error(error)
        raise traducido

    # --- Versiones ------------------------------------------------------------------------

    @staticmethod
    def _activa(c: Connection, instante: dt.datetime | None) -> dict[str, Any] | None:
        """La más nueva hasta ``instante``; con ``None``, la más nueva."""
        consulta = (
            select(_V.c.id, _V.c.loaded_at).order_by(_V.c.loaded_at.desc(), _V.c.id.desc()).limit(1)
        )
        if instante is not None:
            consulta = consulta.where(_V.c.loaded_at <= instante)
        fila = c.execute(consulta).mappings().first()
        return None if fila is None else dict(fila)

    def activa(self, instante: dt.datetime) -> VersionConfiguracion | None:
        limite = instante_utc(instante, "instante")
        fila = self._leer(lambda c: self._activa(c, limite))
        if fila is None:
            return None
        # Una versión guardada no cambia: su contenido solo se lee la primera vez.
        ultima = self._ultima
        if ultima is None or ultima.id != fila["id"]:
            ultima = self._ultima = self.version(fila["id"])
        return ultima

    def version(self, id_: int) -> VersionConfiguracion | None:
        exigir_tipo(id_, int, "id_")
        fila = self._leer(lambda c: _una(c, _V, _V.c.id == id_))
        return None if fila is None else configuracion_de_fila(fila)

    def cambio(self, id_: int) -> Cambio | None:
        exigir_tipo(id_, int, "id_")
        fila = self._leer(lambda c: _una(c, _X, _X.c.config_version_id == id_))
        return None if fila is None else _filas.cambio_de_fila(fila)

    def historial(self, instante: dt.datetime, maximo: int) -> tuple[VersionGuardada, ...]:
        limite = instante_utc(instante, "instante")
        consulta = (
            select(_V.c.id, _V.c.version, _V.c.sha256, _V.c.source_file, _V.c.loaded_at, *_X.c)
            .select_from(_V.outerjoin(_X, _X.c.config_version_id == _V.c.id))
            .where(_V.c.loaded_at <= limite)
            .order_by(_V.c.loaded_at.desc(), _V.c.id.desc())
            .limit(maximo)
        )
        filas = self._leer(lambda c: [dict(f) for f in c.execute(consulta).mappings()])
        return tuple(
            _filas.version_de_fila(
                f, None if f["config_version_id"] is None else _filas.cambio_de_fila(f)
            )
            for f in filas
        )

    def guardar(
        self, configuracion: ConfiguracionVersionada, cambio: CambioNuevo, ahora: dt.datetime
    ) -> VersionConfiguracion:
        instante = instante_utc(ahora, "ahora")

        def tx(c: Connection) -> VersionConfiguracion:
            c.execute(select(func.pg_advisory_xact_lock(_CANDADO)))
            # Sin instante: si el reloj del equipo se atrasó, la última guardada sigue contando.
            ultima = self._activa(c, None)
            if ultima is None or ultima["id"] != cambio.base:
                raise BaseCambiada
            cargada_en = max(instante, instante_utc(ultima["loaded_at"]) + _UN_MICROSEGUNDO)
            fila = fila_configuracion(configuracion, cargada_en, None)
            id_ = c.execute(
                _V.insert().values(**_valores(_V, fila)).returning(_V.c.id)
            ).scalar_one()
            c.execute(_X.insert().values(**_filas.fila_cambio(id_, cambio, cargada_en)))
            return configuracion_de_fila({**fila, "id": id_})

        return self._escribir(tx)

    def anotar_avance(self, id_: int, avance: Avance) -> None:
        exigir_tipo(id_, int, "id_")
        cambio = (
            _X.update().where(_X.c.config_version_id == id_).values(**_filas.fila_avance(avance))
        )
        self._escribir(lambda c: c.execute(cambio))

    # --- Ofertas --------------------------------------------------------------------------

    def ofertas(self, instante: dt.datetime) -> tuple[OfertaVigente, ...]:
        titulo = (
            select(_O.c.title)
            .where(_O.c.observation_id == _E.c.offer_observation_id)
            .order_by(_O.c.observed_at)
            .limit(1)
            .scalar_subquery()
        )
        consulta = (
            select(
                _E.c.id,
                _E.c.result,
                _E.c.alert_level,
                _P.c.brand,
                _P.c.model,
                titulo.label("t"),
                _K.c.total_profit,
            )
            .select_from(
                _E.outerjoin(_P, _P.c.id == _E.c.product_id).outerjoin(
                    _K, and_(_K.c.evaluation_id == _E.c.id, _K.c.channel == _E.c.chosen_channel)
                )
            )
            .where(_E.c.id.in_(consulta_vigentes(instante)))
            .order_by(
                case(_filas.ORDEN_DE_RESULTADOS, value=_E.c.result),
                _E.c.evaluated_at.desc(),
                _E.c.id,
            )
        )
        filas = self._leer(lambda c: [dict(f) for f in c.execute(consulta).mappings()])
        from oip.persistencia.lectura.memoria import _nombre

        return tuple(
            _filas.oferta_de_fila(
                f, _nombre(f, None if f["t"] is None else {"title": f["t"]}), f["total_profit"]
            )
            for f in filas
        )

    def contextos(self, ids: Iterable[UUID]) -> Mapping[UUID, ContextoEvaluacion]:
        consulta = select(_E.c.id, cast(_E.c.input_snapshot, Text)).where(
            _E.c.id.in_(list(ids)), _E.c.input_snapshot.is_not(None)
        )
        filas = self._leer(lambda c: [tuple(f) for f in c.execute(consulta)])
        contextos: dict[UUID, ContextoEvaluacion] = {}
        for id_, entrada in filas:
            with _filas.si_se_puede_leer():
                contextos[id_] = ContextoEvaluacion.desde_json(entrada)
        return contextos
