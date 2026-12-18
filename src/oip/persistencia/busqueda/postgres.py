"""``RepositorioBusquedaPostgres`` (CMP-77; CTR-30): TAB-30 y TAB-31 sobre PostgreSQL.

En producción conecta como ``oip_ingesta`` (MIG-0011): ``SELECT, INSERT, UPDATE`` en TAB-30,
``SELECT, INSERT, UPDATE, DELETE`` en TAB-31 (``guardar_lista`` reemplaza las opciones) y
``SELECT`` en ``client_request`` **sin** ``client_alias``. ``oip-avisos`` usa solo
``avisos_pendientes`` y ``marcar_aviso`` (``SELECT`` en TAB-30 y TAB-31 y ``UPDATE`` de
``late_notified_at`` y ``ready_notified_at``). Cada método que escribe es una transacción; todo
error de la base sale por ``traducir_error`` (sin SQL, parámetros, URL ni valores; RNF-8).

Transiciones condicionales (DEC-176): ``crear`` con ``solo_si_no_hay`` toma un candado de
transacción por solicitud (``pg_advisory_xact_lock``) para que dos vueltas no creen dos
búsquedas; ``guardar_plan``, ``guardar_lista`` y ``marcar_aviso`` actualizan con ``WHERE`` sobre
el estado que leyeron y, si no cambió ninguna fila, no escriben nada más.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import Connection, Engine, Text, cast, func, literal, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import SQLAlchemyError

from oip.adquisicion.planificador import Trabajo
from oip.busqueda.modelos import EstadoComercio, Item, ListaDeOpciones, TipoItem, normalizar_modelo
from oip.persistencia import tablas as tablas_b
from oip.persistencia.adquisicion import _filas as filas_a
from oip.persistencia.adquisicion import tablas as tablas_a
from oip.persistencia.busqueda import _filas, tablas
from oip.persistencia.busqueda.memoria import ESQUEMAS_SIN_BUSQUEDA, solicitud_de_filas
from oip.persistencia.busqueda.protocolo import (
    AvisoBusqueda,
    Busqueda,
    OpcionGuardada,
    SolicitudGuardada,
    TipoAvisoBusqueda,
)
from oip.persistencia.busqueda.tablas import EstadoBusqueda
from oip.persistencia.repositorios import ErrorRepositorio
from oip.persistencia.repositorios._columnas import exigir_tipo, instante_utc
from oip.persistencia.repositorios.conexion import traducir_error

__all__ = ["RepositorioBusquedaPostgres"]

T = TypeVar("T")

_S, _O = tablas.client_search, tablas.client_search_option
_CR, _LR, _CV = tablas_b.client_request, tablas_b.load_run, tablas_b.config_version
_J = tablas_a.crawl_job
#: Columnas de ``client_request`` que puede leer ``oip_ingesta`` (todas menos el alias).
_COLUMNAS_SOLICITUD = tuple(c for c in _CR.columns if c.name != "client_alias")
_ABIERTOS = (EstadoBusqueda.BUSCANDO.value, EstadoBusqueda.PARCIAL.value)


def _jsonb(texto: str) -> Any:
    return cast(literal(texto, Text), JSONB)


def _alfanumerico(texto: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", texto.upper())


class RepositorioBusquedaPostgres:
    """Implementación de ``RepositorioBusqueda`` sobre un ``Engine`` de PostgreSQL."""

    def __init__(self, motor: Engine) -> None:
        if not isinstance(motor, Engine):
            raise TypeError("motor: se esperaba un sqlalchemy.Engine")
        self._motor = motor

    def __repr__(self) -> str:
        return "RepositorioBusquedaPostgres()"  # sin la URL (RNF-8)

    def cerrar_conexiones(self) -> None:
        self._motor.dispose()

    def _correr(self, funcion: Callable[[Connection], T]) -> T:
        traducido: ErrorRepositorio | None = None
        try:
            with self._motor.begin() as conexion:
                return funcion(conexion)
        except SQLAlchemyError as error:
            traducido = traducir_error(error)
        raise traducido

    # --- Solicitudes --------------------------------------------------------------------

    def _solicitudes(self, *condiciones: Any) -> tuple[SolicitudGuardada, ...]:
        consulta = (
            select(*_COLUMNAS_SOLICITUD, _LR.c.finished_at, _LR.c.config_version_id)
            .select_from(_CR.join(_LR, _LR.c.id == _CR.c.load_run_id))
            .where(_LR.c.finished_at.is_not(None), *condiciones)
            .order_by(_LR.c.finished_at, _CR.c.id)
        )

        def tx(c: Connection) -> list[dict[str, Any]]:
            return [dict(r._mapping) for r in c.execute(consulta)]

        salida = []
        for f in self._correr(tx):
            carga = {"finished_at": f["finished_at"], "config_version_id": f["config_version_id"]}
            salida.append(solicitud_de_filas(f, carga))
        return tuple(salida)

    def solicitudes_sin_busqueda(self) -> tuple[SolicitudGuardada, ...]:
        con_busqueda = select(_S.c.id).where(_S.c.client_request_id == _CR.c.id).exists()
        esquema = (
            select(_CV.c.schema_version)
            .where(_CV.c.id == _LR.c.config_version_id)
            .scalar_subquery()
        )
        return self._solicitudes(~con_busqueda, esquema.not_in(sorted(ESQUEMAS_SIN_BUSQUEDA)))

    def solicitud(self, id_: UUID) -> SolicitudGuardada | None:
        exigir_tipo(id_, UUID, "id_")
        leidas = self._solicitudes(_CR.c.id == id_)
        return leidas[0] if leidas else None

    def productos_de(self, item: Item) -> tuple[UUID, ...]:
        if not isinstance(item, Item):
            raise TypeError("item: se esperaba un Item")
        p, pi = tablas_b.product, tablas_b.product_identifier
        if item.tipo is TipoItem.GTIN:
            consulta = select(pi.c.product_id).where(pi.c.kind == "gtin", pi.c.value == item.clave)
            ids = self._correr(lambda c: [r[0] for r in c.execute(consulta)])
            return tuple(sorted(set(ids), key=str))
        # Filtro grueso en SQL (solo letras y dígitos) y el exacto con ``normalizar_modelo``.
        grueso = func.regexp_replace(func.upper(p.c.model), "[^0-9A-Z]", "", "g")
        consulta = select(p.c.id, p.c.model).where(grueso == _alfanumerico(item.clave))
        filas = self._correr(lambda c: [tuple(r) for r in c.execute(consulta)])
        ids = {i for i, modelo in filas if normalizar_modelo(modelo) == item.clave}
        return tuple(sorted(ids, key=str))

    # --- Búsquedas ----------------------------------------------------------------------

    def crear(
        self, solicitud: SolicitudGuardada, iniciada_en: dt.datetime, *, solo_si_no_hay: bool
    ) -> int | None:
        if not isinstance(solicitud, SolicitudGuardada):
            raise TypeError("solicitud: se esperaba una SolicitudGuardada")
        # Sin los nulos: un ``None`` en JSONB se escribiría como el JSON ``null`` y no como
        # ``NULL`` (``retailer_states`` es ``NULL`` hasta que se planea).
        fila = {
            k: v
            for k, v in _filas.fila_busqueda_nueva(solicitud, iniciada_en).items()
            if v is not None
        }

        def tx(c: Connection) -> int | None:
            if solo_si_no_hay:
                c.execute(
                    select(func.pg_advisory_xact_lock(func.hashtextextended(str(solicitud.id), 73)))
                )
                hay = c.execute(
                    select(_S.c.id).where(_S.c.client_request_id == solicitud.id).limit(1)
                ).first()
                if hay is not None:
                    return None
            return c.execute(_S.insert().values(**fila).returning(_S.c.id)).scalar_one()

        return self._correr(tx)

    def _busquedas(self, *condiciones: Any) -> tuple[Busqueda, ...]:
        consulta = select(_S).where(*condiciones).order_by(_S.c.id)
        filas = self._correr(lambda c: [dict(r._mapping) for r in c.execute(consulta)])
        return tuple(_filas.busqueda_de_fila(f) for f in filas)

    def leer(self, numero: int) -> Busqueda | None:
        exigir_tipo(numero, int, "numero")
        leidas = self._busquedas(_S.c.id == numero)
        return leidas[0] if leidas else None

    def abiertas(self) -> tuple[Busqueda, ...]:
        return self._busquedas(_S.c.state.in_(_ABIERTOS))

    def listar(self, *, estado: EstadoBusqueda | None = None) -> tuple[Busqueda, ...]:
        if estado is None:
            return self._busquedas()
        return self._busquedas(_S.c.state == EstadoBusqueda(estado).value)

    def guardar_plan(
        self,
        numero: int,
        comercios: Mapping[str, EstadoComercio],
        trabajos: Sequence[Trabajo],
        ahora: dt.datetime,
    ) -> bool:
        exigir_tipo(numero, int, "numero")
        instante = instante_utc(ahora, "ahora")
        for t in trabajos:
            if t.busqueda != numero:
                raise ValueError("crawl_job.search_id: cada trabajo es de esta búsqueda")
        filas = [filas_a.fila_trabajo(t) for t in trabajos]
        estados = _filas.json_comercios(comercios)

        def tx(c: Connection) -> bool:
            cambio = c.execute(
                _S.update()
                .where(_S.c.id == numero, _S.c.planned_at.is_(None))
                .values(planned_at=instante, retailer_states=_jsonb(estados))
            )
            if cambio.rowcount != 1:
                return False
            for fila in filas:
                c.execute(_J.insert().values(**fila))
            return True

        return self._correr(tx)

    def trabajos(self, numero: int) -> tuple[Trabajo, ...]:
        exigir_tipo(numero, int, "numero")
        consulta = select(_J).where(_J.c.search_id == numero)
        filas = self._correr(lambda c: [dict(r._mapping) for r in c.execute(consulta)])
        filas.sort(key=lambda f: str(f["id"]))
        return tuple(filas_a.trabajo_de_fila(f) for f in filas)

    def guardar_lista(
        self,
        numero: int,
        lista: ListaDeOpciones,
        estado: EstadoBusqueda,
        comercios: Mapping[str, EstadoComercio],
        ahora: dt.datetime,
    ) -> bool:
        exigir_tipo(numero, int, "numero")
        cambios = _filas.cambios_lista(lista, EstadoBusqueda(estado), comercios, ahora)
        cambios["retailer_states"] = _jsonb(cambios["retailer_states"])
        filas = _filas.filas_opciones(numero, _filas.opciones_de_lista(lista))

        def tx(c: Connection) -> bool:
            cambio = c.execute(
                _S.update()
                .where(_S.c.id == numero, _S.c.state != EstadoBusqueda.LISTA.value)
                .values(**cambios)
            )
            if cambio.rowcount != 1:
                return False
            c.execute(_O.delete().where(_O.c.search_id == numero))
            for fila in filas:
                c.execute(_O.insert().values(**fila))
            return True

        return self._correr(tx)

    def opciones(self, numero: int) -> tuple[OpcionGuardada, ...]:
        exigir_tipo(numero, int, "numero")
        consulta = select(_O).where(_O.c.search_id == numero).order_by(_O.c.position)
        filas = self._correr(lambda c: [dict(r._mapping) for r in c.execute(consulta)])
        return tuple(_filas.opcion_de_fila(f) for f in filas)

    # --- Avisos ------------------------------------------------------------------------

    def avisos_pendientes(self) -> tuple[AvisoBusqueda, ...]:
        tarde = (_S.c.state == EstadoBusqueda.PARCIAL.value) & _S.c.late_notified_at.is_(None)
        lista = (_S.c.state == EstadoBusqueda.LISTA.value) & _S.c.ready_notified_at.is_(None)
        salida = []
        for busqueda in self._busquedas(tarde | lista):
            if busqueda.estado is EstadoBusqueda.PARCIAL:
                salida.append(AvisoBusqueda(TipoAvisoBusqueda.TARDE, busqueda, None))
                continue
            recomendada = next((o for o in self.opciones(busqueda.numero) if o.recomendada), None)
            salida.append(AvisoBusqueda(TipoAvisoBusqueda.LISTA, busqueda, recomendada))
        return tuple(salida)

    def marcar_aviso(self, numero: int, tipo: TipoAvisoBusqueda, ahora: dt.datetime) -> bool:
        exigir_tipo(numero, int, "numero")
        tipo = TipoAvisoBusqueda(tipo)
        instante = instante_utc(ahora, "ahora")
        if tipo is TipoAvisoBusqueda.TARDE:
            columna, estado = _S.c.late_notified_at, EstadoBusqueda.PARCIAL
        else:
            columna, estado = _S.c.ready_notified_at, EstadoBusqueda.LISTA

        def tx(c: Connection) -> bool:
            cambio = c.execute(
                _S.update()
                .where(_S.c.id == numero, columna.is_(None), _S.c.state == estado.value)
                .values({columna.name: instante})
            )
            return cambio.rowcount == 1

        return self._correr(tx)
