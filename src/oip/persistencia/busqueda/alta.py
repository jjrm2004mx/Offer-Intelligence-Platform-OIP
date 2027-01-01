"""Guardar la solicitud de un cliente desde el tablero (CMP-99; CTR-37; DEC-364; MIG-0014).

``guardar`` deja en **una** transacción lo mismo que deja el cargador (``load_run`` ya terminada,
con ``tablero`` como archivo, y ``client_request``) y además su búsqueda ``BUSCANDO`` (TAB-30), para
que la pantalla la pueda abrir enseguida. ``oip-ingesta`` la planea en su siguiente vuelta.

Si la misma solicitud ya se pidió hoy (misma huella, DEC-250) no se duplica: con su última búsqueda
sin terminar se devuelve esa, así un doble clic no pide dos veces; si ya terminó, se crea otra
búsqueda de la misma solicitud, igual que ``oip solicitud buscar`` (D2, "repetir más tarde").

En PostgreSQL escribe el rol ``oip_config``, el único del tablero que puede: ``INSERT`` en las tres
tablas y ``SELECT`` solo de las columnas con que se reconoce una repetida. No lee ningún alias.
"""

from __future__ import annotations

import datetime as dt
import threading
from dataclasses import dataclass
from typing import Protocol, runtime_checkable
from uuid import UUID

from sqlalchemy import Connection, Engine, func, select
from sqlalchemy.exc import SQLAlchemyError

from oip.catalogos import TipoRegistro
from oip.entradas.capturas import SolicitudCliente
from oip.entradas.cargador import huella_captura
from oip.persistencia import tablas as tablas_b
from oip.persistencia.busqueda import _filas, tablas
from oip.persistencia.busqueda.memoria import RepositorioBusquedaMemoria
from oip.persistencia.busqueda.protocolo import SolicitudGuardada
from oip.persistencia.busqueda.tablas import EstadoBusqueda
from oip.persistencia.configurable import ORIGEN_TABLERO
from oip.persistencia.repositorios import (
    CapturaNueva,
    Carga,
    ErrorRepositorio,
    ReporteCarga,
    RepositorioMemoria,
)
from oip.persistencia.repositorios._columnas import instante_utc
from oip.persistencia.repositorios._filas import cambios_reporte, fila_captura, fila_carga
from oip.persistencia.repositorios.conexion import traducir_error
from oip.persistencia.repositorios.postgres import _insertar

__all__ = [
    "NoSePuedePedir",
    "RepositorioAltas",
    "RepositorioAltasMemoria",
    "RepositorioAltasPostgres",
    "SolicitudNueva",
]

_S, _CR, _LR = tablas.client_search, tablas_b.client_request, tablas_b.load_run
#: Semilla del candado por solicitud: su huella, no su id (que cambia en cada intento).
_CANDADO = 1452


class NoSePuedePedir(ErrorRepositorio):
    """Falta la conexión con permiso de escribir (rol ``oip_config``)."""

    def __init__(self) -> None:
        super().__init__("el tablero no tiene permiso de guardar solicitudes")


@dataclass(frozen=True, slots=True)
class SolicitudNueva:
    """Una solicitud ya revisada, con los ids que tendría si es nueva."""

    id: UUID
    id_carga: UUID
    solicitud: SolicitudCliente
    id_configuracion: int
    extra: bool = False  # usar consultas extra del mes si se acabaron las del día (DEC-389)

    @property
    def huella(self) -> str:
        return huella_captura(TipoRegistro.CLIENT_REQUEST, self.solicitud)

    def _carga(self, ahora: dt.datetime) -> Carga:
        return Carga(
            id=self.id_carga,
            archivo=ORIGEN_TABLERO,
            sha256_archivo=self.huella,
            formato="jsonl",
            iniciada_en=ahora,
            id_version_configuracion=self.id_configuracion,
        )

    def _captura(self, ahora: dt.datetime) -> CapturaNueva:
        return CapturaNueva(self.id, self.solicitud, self.huella, self.id_carga, ahora)

    def _guardada(self, id_: UUID, ahora: dt.datetime) -> SolicitudGuardada:
        return SolicitudGuardada(id_, self.solicitud, ahora, self.id_configuracion, self.extra)


@runtime_checkable
class RepositorioAltas(Protocol):
    @property
    def puede_guardar(self) -> bool: ...

    def guardar(self, nueva: SolicitudNueva, ahora: dt.datetime) -> int:
        """El número de la búsqueda (ver el docstring del módulo). Levanta ``NoSePuedePedir`` sin
        permiso de escribir."""
        ...


def _reporte(ahora: dt.datetime) -> ReporteCarga:
    return ReporteCarga(ahora, cargados=1, rechazados=0, duplicados=0, rechazados_por_motivo={})


class RepositorioAltasMemoria:
    """Pruebas y desarrollo, sobre los repositorios en memoria de las partes B y D."""

    def __init__(
        self,
        base: RepositorioMemoria,
        busquedas: RepositorioBusquedaMemoria,
        *,
        puede_guardar: bool = True,
    ) -> None:
        self._base = base
        self._busquedas = busquedas
        self._puede_guardar = puede_guardar
        self._candado = threading.Lock()

    @property
    def puede_guardar(self) -> bool:
        return self._puede_guardar

    def guardar(self, nueva: SolicitudNueva, ahora: dt.datetime) -> int:
        if not self._puede_guardar:
            raise NoSePuedePedir
        with self._candado:
            id_ = nueva.id
            for f in self._base.filas(_CR):
                if f["idempotency_key"] == nueva.huella:
                    id_ = f["id"]
            propias = [
                f for f in self._busquedas.filas(_S) if f["client_request_id"] == id_
            ]  # por número
            if propias and propias[-1]["state"] != EstadoBusqueda.LISTA.value:
                return propias[-1]["id"]  # type: ignore[no-any-return]
            if id_ == nueva.id:
                self._base.iniciar_carga(nueva._carga(ahora))
                self._base.guardar_captura(nueva._captura(ahora))
                self._base.terminar_carga(nueva.id_carga, _reporte(ahora))
            numero = self._busquedas.crear(nueva._guardada(id_, ahora), ahora, solo_si_no_hay=False)
            if numero is None:  # pragma: no cover - sin ``solo_si_no_hay`` siempre crea
                raise ErrorRepositorio("client_search: no se creó la búsqueda")
            return numero


class RepositorioAltasPostgres:
    """Sobre PostgreSQL, con el motor del rol ``oip_config`` (``None``: solo lectura)."""

    def __init__(self, escritor: Engine | None) -> None:
        if escritor is not None and not isinstance(escritor, Engine):
            raise TypeError("escritor: se esperaba un sqlalchemy.Engine")
        self._escritor = escritor

    def __repr__(self) -> str:
        return "RepositorioAltasPostgres()"  # sin la URL (RNF-8)

    @property
    def puede_guardar(self) -> bool:
        return self._escritor is not None

    def guardar(self, nueva: SolicitudNueva, ahora: dt.datetime) -> int:
        if self._escritor is None:
            raise NoSePuedePedir
        instante = instante_utc(ahora, "ahora")
        carga = fila_carga(nueva._carga(instante))
        carga.update(cambios_reporte(carga, _reporte(instante)))  # ya terminada
        _, captura = fila_captura(nueva._captura(instante))

        def tx(c: Connection) -> int:
            huella = nueva.huella
            c.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(huella, _CANDADO))))
            id_ = c.execute(select(_CR.c.id).where(_CR.c.idempotency_key == huella)).scalar()
            if id_ is not None:
                ultima = c.execute(
                    select(_S.c.id, _S.c.state)
                    .where(_S.c.client_request_id == id_)
                    .order_by(_S.c.id.desc())
                    .limit(1)
                ).first()
                if ultima is not None and ultima.state != EstadoBusqueda.LISTA.value:
                    return ultima.id  # type: ignore[no-any-return]
            else:
                id_ = nueva.id
                _insertar(c, _LR, carga)
                _insertar(c, _CR, captura)
            # Sin los nulos: ``None`` en un JSONB se escribiría como el JSON ``null``.
            busqueda = _filas.fila_busqueda_nueva(nueva._guardada(id_, instante), instante)
            valores = {k: v for k, v in busqueda.items() if v is not None}
            return c.execute(  # type: ignore[no-any-return]
                _S.insert().values(**valores).returning(_S.c.id)
            ).scalar_one()

        traducido: ErrorRepositorio | None = None
        try:
            with self._escritor.begin() as conexion:
                return tx(conexion)
        except SQLAlchemyError as error:
            traducido = traducir_error(error)
        raise traducido
