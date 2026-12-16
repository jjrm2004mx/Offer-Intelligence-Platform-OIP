"""``RepositorioAvisosPostgres`` (CMP-53; CTR-18): TAB-13 a TAB-19 sobre PostgreSQL.

En producción conecta como ``oip_avisos`` (CTR-21, MIG-0007): ``SELECT`` en lo que lee la web
más ``store_visit`` y ``opportunity_outcome``, ``INSERT`` y ``UPDATE`` solo en TAB-13 a TAB-19.
Cada método que escribe es una transacción; "guardar" es ``INSERT … ON CONFLICT (clave
primaria) DO UPDATE``. Todo error de la base sale por ``traducir_error`` (sin SQL, parámetros,
URL ni valores; RNF-8) y fuera del ``except``, para que no quede encadenado.

Las lecturas de la parte B usan lo de la parte B: las vigentes, ``RepositorioPostgres
.oportunidades_abiertas`` (CMP-25); las visitas, ``store_visit``. Los textos se ordenan con
``COLLATE "C"`` para que el orden sea el mismo que en memoria.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import Connection, Engine, Table, and_, func, literal, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError

from oip.avisos.bot import EventoBot
from oip.avisos.ventana import Ventana
from oip.configuracion import Configuracion
from oip.evaluacion.contexto import RegistroEvaluacion
from oip.persistencia import tablas as tablas_b
from oip.persistencia.avisos import _filas, tablas
from oip.persistencia.avisos.protocolo import (
    Aviso,
    AvisoDeTienda,
    CandadoOcupado,
    CandadoPerdido,
    ClaseAviso,
    DecisionGuardada,
    EstadoDeViajeGuardado,
    Intento,
    ReConsultaGuardada,
    ViajeGuardado,
)
from oip.persistencia.repositorios import (
    CapturaNueva,
    Carga,
    ErrorRepositorio,
    ReporteCarga,
    RepositorioPostgres,
)
from oip.persistencia.repositorios import _filas as _filas_b
from oip.persistencia.repositorios._columnas import Fila, exigir_tipo, instante_utc
from oip.persistencia.repositorios.conexion import traducir_error
from oip.persistencia.repositorios.postgres import _bind as _bind_b
from oip.persistencia.repositorios.postgres import _insertar as _insertar_b
from oip.persistencia.vigente import consulta_vigentes
from oip.registros.historial import Visita

__all__ = ["CLAVE_CANDADO", "RepositorioAvisosPostgres"]

#: Clave del candado consultivo de sesión (``pg_try_advisory_lock``) de ``oip-avisos`` (T61):
#: "OIP_AVIS" en ASCII. Vale por base: ``oip_test`` y ``oip`` no se estorban.
CLAVE_CANDADO = 0x4F49505F41564953

#: El candado sigue siendo de esta sesión (una clave ``bigint`` se guarda en ``classid`` y
#: ``objid`` con ``objsubid`` = 1).
_SIGUE_EL_CANDADO = text(
    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted"
    " AND pid = pg_backend_pid() AND objsubid = 1"
    " AND ((classid::bigint << 32) | objid::bigint) = :clave"
)

T = TypeVar("T")

_A, _DE, _I = tablas.alert, tablas.alert_decision, tablas.alert_attempt
_E, _V, _R, _N = tablas.trip_state, tablas.trip, tablas.availability_check, tablas.store_notice
_SV = tablas_b.store_visit
_B = tablas.bot_event


def _c(columna: Any) -> Any:
    """Orden de texto byte a byte (como ``sorted`` en memoria)."""
    return columna.collate("C")


def _insertar(c: Connection, tabla: Table, fila: Fila) -> None:
    c.execute(tabla.insert().values(**fila))


def _guardar(c: Connection, tabla: Table, fila: Fila) -> None:
    """Inserta o reemplaza por la clave primaria."""
    pk = [col.name for col in tabla.primary_key.columns]
    consulta = pg_insert(tabla).values(**fila)
    cambios = {n: consulta.excluded[n] for n in fila if n not in pk}
    c.execute(consulta.on_conflict_do_update(index_elements=pk, set_=cambios))


def _leer(
    c: Connection, tabla: Table, *condiciones: Any, orden: tuple[Any, ...] = ()
) -> list[Fila]:
    consulta = select(tabla).where(*condiciones).order_by(*orden)
    return [dict(r._mapping) for r in c.execute(consulta)]


class _CandadoPostgres:
    """El candado tomado en la conexión ``conexion``, que queda abierta mientras dura."""

    def __init__(self, conexion: Connection) -> None:
        self._conexion = conexion

    def comprobar(self) -> None:
        perdido = False
        try:
            cuenta = self._conexion.execute(_SIGUE_EL_CANDADO, {"clave": CLAVE_CANDADO}).scalar()
            self._conexion.commit()
            perdido = cuenta != 1
        except SQLAlchemyError:
            perdido = True
        if perdido:
            raise CandadoPerdido


class RepositorioAvisosPostgres:
    """Implementación de ``RepositorioAvisos`` sobre un ``Engine`` de PostgreSQL."""

    def __init__(self, motor: Engine) -> None:
        if not isinstance(motor, Engine):
            raise TypeError("motor: se esperaba un sqlalchemy.Engine")
        self._motor = motor
        self._base = RepositorioPostgres(motor)

    def __repr__(self) -> str:
        return "RepositorioAvisosPostgres()"  # sin la URL (RNF-8)

    @property
    def base(self) -> RepositorioPostgres:
        """El repositorio de la parte B sobre el mismo motor (lo usa el servicio, T59)."""
        return self._base

    def cerrar(self) -> None:
        """Cierra las conexiones del motor."""
        self._motor.dispose()

    @contextmanager
    def candado(self) -> Iterator[_CandadoPostgres]:
        """``pg_try_advisory_lock`` de sesión en una conexión propia que queda abierta (sin
        transacción) mientras dura; al salir se suelta y, si no se pudo soltar, la conexión se
        descarta para que el candado no se quede en el pool. Si el proceso muere, PostgreSQL lo
        suelta al cerrarse la conexión."""
        traducido: ErrorRepositorio | None = None
        try:
            conexion = self._motor.connect()
        except SQLAlchemyError as error:
            traducido = traducir_error(error)
        if traducido is not None:
            raise traducido
        try:
            tomado = False
            try:
                tomado = bool(
                    conexion.execute(select(func.pg_try_advisory_lock(CLAVE_CANDADO))).scalar()
                )
                conexion.commit()
            except SQLAlchemyError as error:
                traducido = traducir_error(error)
            if traducido is not None:
                raise traducido
            if not tomado:
                raise CandadoOcupado
            try:
                yield _CandadoPostgres(conexion)
            finally:
                try:
                    conexion.execute(select(func.pg_advisory_unlock(CLAVE_CANDADO)))
                    conexion.commit()
                except SQLAlchemyError:
                    conexion.invalidate()
        finally:
            conexion.close()

    def _correr(self, funcion: Callable[[Connection], T]) -> T:
        traducido: ErrorRepositorio | None = None
        try:
            with self._motor.begin() as conexion:
                return funcion(conexion)
        except SQLAlchemyError as error:
            traducido = traducir_error(error)
        raise traducido

    # --- Parte B ----------------------------------------------------------------------

    def vigentes_para_avisos(self, ahora: dt.datetime) -> tuple[RegistroEvaluacion, ...]:
        return self._base.oportunidades_abiertas(instante=instante_utc(ahora, "ahora"))

    def vigentes_ya_no_recomendadas(self, ahora: dt.datetime) -> tuple[RegistroEvaluacion, ...]:
        vigentes = consulta_vigentes(instante_utc(ahora, "ahora")).subquery()
        e = tablas_b.evaluation
        consulta = (
            select(e.c.id)
            .join(vigentes, vigentes.c.id == e.c.id)
            .where(e.c.no_longer_recommended.is_(True))
            .order_by(e.c.listing_id)
        )
        ids = self._correr(lambda c: list(c.execute(consulta).scalars()))
        return tuple(self._base.leer_evaluacion(i) for i in ids)  # type: ignore[misc]

    def visitas(self, tienda: str, *, instante: dt.datetime) -> tuple[Visita, ...]:
        exigir_tipo(tienda, str, "tienda")
        limite = instante_utc(instante)
        columnas = ("id", "store_code", "product_id", "evaluation_id", "result", "visited_at")
        consulta = (
            select(*(_SV.c[n] for n in columnas))
            .where(_SV.c.store_code == tienda, _SV.c.captured_at <= limite)
            .where(_SV.c.visited_at <= limite)
            .order_by(_SV.c.visited_at, _SV.c.id)
        )

        def tx(c: Connection) -> list[Fila]:
            return [dict(r._mapping) for r in c.execute(consulta)]

        return tuple(_filas.visita_de_fila(f) for f in self._correr(tx))

    # --- TAB-14 -----------------------------------------------------------------------

    def guardar_decision(self, decision: DecisionGuardada) -> None:
        fila = _filas.fila_decision(decision)
        self._correr(lambda c: _guardar(c, _DE, fila))

    def decision(self, evaluacion: UUID) -> DecisionGuardada | None:
        exigir_tipo(evaluacion, UUID, "evaluacion")
        filas = self._correr(lambda c: _leer(c, _DE, _DE.c.evaluation_id == evaluacion))
        return _filas.decision_de_fila(filas[0]) if filas else None

    def decisiones_pendientes(self) -> tuple[DecisionGuardada, ...]:
        filas = self._correr(
            lambda c: _leer(
                c,
                _DE,
                _DE.c.decision.in_(_filas.NO_FINALES),
                orden=(_DE.c.decided_at, _DE.c.evaluation_id),
            )
        )
        return tuple(_filas.decision_de_fila(f) for f in filas)

    def ultimo_entregado(
        self, producto: UUID, cadena: str, *, instante: dt.datetime
    ) -> tuple[Aviso, tuple[DecisionGuardada, ...]] | None:
        exigir_tipo(producto, UUID, "producto")
        exigir_tipo(cadena, str, "cadena")
        limite = instante_utc(instante)
        de_la_clave = and_(_DE.c.product_id == producto, _DE.c.chain == cadena)

        def tx(c: Connection) -> tuple[Fila, list[Fila]] | None:
            consulta = (
                select(_A)
                .join(_DE, _DE.c.alert_id == _A.c.id)
                .where(de_la_clave, _A.c.kind != ClaseAviso.TIENDA.value)
                .where(_A.c.delivered_at.is_not(None), _A.c.delivered_at <= limite)
                .order_by(_A.c.delivered_at.desc(), _A.c.id.desc())
                .limit(1)
            )
            aviso = c.execute(consulta).first()
            if aviso is None:
                return None
            suyas = _leer(
                c,
                _DE,
                de_la_clave,
                _DE.c.alert_id == aviso.id,
                orden=(_DE.c.decided_at, _DE.c.evaluation_id),
            )
            return dict(aviso._mapping), suyas

        resultado = self._correr(tx)
        if resultado is None:
            return None
        aviso, suyas = resultado
        return _filas.aviso_de_fila(aviso), tuple(_filas.decision_de_fila(f) for f in suyas)

    def decisiones_del_aviso(self, aviso: UUID) -> tuple[DecisionGuardada, ...]:
        exigir_tipo(aviso, UUID, "aviso")
        filas = self._correr(
            lambda c: _leer(
                c, _DE, _DE.c.alert_id == aviso, orden=(_DE.c.decided_at, _DE.c.evaluation_id)
            )
        )
        return tuple(_filas.decision_de_fila(f) for f in filas)

    # --- TAB-13 y TAB-17 --------------------------------------------------------------

    def guardar_aviso(
        self,
        aviso: Aviso,
        decisiones: Iterable[DecisionGuardada] = (),
        aviso_de_tienda: AvisoDeTienda | None = None,
    ) -> None:
        fila = _filas.fila_aviso(aviso)
        otras = [_filas.fila_decision(d) for d in decisiones]
        tienda = None if aviso_de_tienda is None else _filas.fila_aviso_de_tienda(aviso_de_tienda)

        def tx(c: Connection) -> None:
            _guardar(c, _A, fila)
            for f in otras:
                _guardar(c, _DE, f)
            if tienda is not None:
                _guardar(c, _N, tienda)

        self._correr(tx)

    def leer_aviso(self, id_: UUID) -> Aviso | None:
        exigir_tipo(id_, UUID, "id")
        filas = self._correr(lambda c: _leer(c, _A, _A.c.id == id_))
        return _filas.aviso_de_fila(filas[0]) if filas else None

    def guardar_intento(self, intento: Intento, aviso: Aviso | None = None) -> None:
        fila_aviso = None if aviso is None else _filas.fila_aviso(aviso)
        fila = _filas.fila_intento(intento)

        def tx(c: Connection) -> None:
            if fila_aviso is not None:
                _guardar(c, _A, fila_aviso)
            _insertar(c, _I, fila)

        self._correr(tx)

    def intentos(self, aviso: UUID) -> tuple[Intento, ...]:
        exigir_tipo(aviso, UUID, "aviso")
        filas = self._correr(
            lambda c: _leer(c, _I, _I.c.alert_id == aviso, orden=(_I.c.attempted_at,))
        )
        return tuple(_filas.intento_de_fila(f) for f in filas)

    def ventana(self, ahora: dt.datetime, configuracion: Configuracion) -> Ventana:
        limite = instante_utc(ahora, "ahora")

        def tx(c: Connection) -> tuple[list[Fila], list[Fila], list[Fila]]:
            avisos = _leer(c, _A, _A.c.kind.in_(_filas.EN_VENTANA), _A.c.decided_at <= limite)
            decisiones = _leer(
                c,
                _DE,
                _DE.c.decided_at <= limite,
                or_(_DE.c.alert_id.is_not(None), _DE.c.accumulated.is_(True)),
            )
            ids = [f["id"] for f in avisos]
            intentos = (
                _leer(c, _I, _I.c.alert_id.in_(ids), _I.c.attempted_at <= limite) if ids else []
            )
            return avisos, decisiones, intentos

        avisos, decisiones, intentos = self._correr(tx)
        return _filas.armar_ventana(limite, configuracion, avisos, decisiones, intentos)

    def avisos_pendientes(
        self, *, instante: dt.datetime, clases: Iterable[ClaseAviso] | None = None
    ) -> tuple[Aviso, ...]:
        limite = instante_utc(instante)
        codigos = _filas.codigos_de_clase(clases)
        condiciones = [
            _A.c.decided_at <= limite,
            _A.c.delivered_at.is_(None),
            _A.c.undelivered_at.is_(None),
        ]
        if codigos is not None:
            condiciones.append(_A.c.kind.in_(sorted(codigos)))
        filas = self._correr(lambda c: _leer(c, _A, *condiciones, orden=(_A.c.decided_at, _A.c.id)))
        return tuple(_filas.aviso_de_fila(f) for f in filas)

    def resumen_enviado(self, ranura: dt.datetime) -> bool:
        ranura = instante_utc(ranura, "ranura")
        consulta = select(literal(True)).where(_A.c.digest_slot == ranura).limit(1)
        return self._correr(lambda c: c.execute(consulta).first() is not None)

    # --- TAB-15 y TAB-16 --------------------------------------------------------------

    def estados_de_viaje(self) -> tuple[EstadoDeViajeGuardado, ...]:
        filas = self._correr(lambda c: _leer(c, _E, orden=(_E.c.evaluation_id,)))
        return tuple(_filas.estado_de_fila(f) for f in filas)

    def guardar_estado_de_viaje(self, estado: EstadoDeViajeGuardado) -> None:
        fila = _filas.fila_estado(estado)
        self._correr(lambda c: _guardar(c, _E, fila))

    def guardar_viaje(self, viaje: ViajeGuardado) -> None:
        fila = _filas.fila_viaje(viaje)
        self._correr(lambda c: _insertar(c, _V, fila))

    def leer_viaje(self, id_: UUID) -> ViajeGuardado | None:
        exigir_tipo(id_, UUID, "id")
        filas = self._correr(lambda c: _leer(c, _V, _V.c.id == id_))
        return _filas.viaje_de_fila(filas[0]) if filas else None

    # --- TAB-18 -----------------------------------------------------------------------

    def guardar_reconsulta(self, reconsulta: ReConsultaGuardada) -> None:
        fila = _filas.fila_reconsulta(reconsulta)
        self._correr(lambda c: _insertar(c, _R, fila))

    def ultima_reconsulta(
        self, publicacion: UUID, *, exitosa: bool = False
    ) -> ReConsultaGuardada | None:
        exigir_tipo(publicacion, UUID, "publicacion")
        exigir_tipo(exitosa, bool, "exitosa")
        condiciones = [_R.c.listing_id == publicacion]
        if exitosa:
            condiciones.append(_R.c.ok.is_(True))
        consulta = (
            select(_R).where(*condiciones).order_by(_R.c.checked_at.desc(), _R.c.id.desc()).limit(1)
        )
        fila = self._correr(lambda c: c.execute(consulta).first())
        return None if fila is None else _filas.reconsulta_de_fila(fila._mapping)

    # --- TAB-19 -----------------------------------------------------------------------

    def avisos_de_tienda(self, *, abiertos: bool = False) -> tuple[AvisoDeTienda, ...]:
        exigir_tipo(abiertos, bool, "abiertos")
        condiciones = [_N.c.cleared_at.is_(None)] if abiertos else []
        orden = (_c(_N.c.store_code), _c(_N.c.kind), _N.c.raised_at)
        filas = self._correr(lambda c: _leer(c, _N, *condiciones, orden=orden))
        return tuple(_filas.aviso_de_tienda_de_fila(f) for f in filas)

    def guardar_aviso_de_tienda(self, aviso: AvisoDeTienda) -> None:
        fila = _filas.fila_aviso_de_tienda(aviso)
        self._correr(lambda c: _guardar(c, _N, fila))

    # --- TAB-20 -----------------------------------------------------------------------

    def registrar_evento_bot(self, evento: EventoBot) -> bool:
        """``INSERT … ON CONFLICT (update_id) DO NOTHING``: sin ``UPDATE`` (``oip_avisos`` no
        lo tiene en TAB-20)."""
        fila = _filas.fila_evento_bot(evento)

        def tx(c: Connection) -> bool:
            consulta = (
                pg_insert(_B)
                .values(**fila)
                .on_conflict_do_nothing(index_elements=[_B.c.update_id])
                .returning(_B.c.update_id)
            )
            return c.execute(consulta).first() is not None

        return self._correr(tx)

    def ultima_actualizacion_bot(self) -> int | None:
        return self._correr(lambda c: c.execute(select(func.max(_B.c.update_id))).scalar())

    def eventos_bot(self) -> tuple[EventoBot, ...]:
        filas = self._correr(lambda c: _leer(c, _B, orden=(_B.c.update_id,)))
        return tuple(_filas.evento_bot_de_fila(f) for f in filas)

    def guardar_visita_del_bot(self, evento: EventoBot, carga: Carga, visita: CapturaNueva) -> bool:
        """Solo ``INSERT`` (MIG-0008: ``oip_avisos`` no tiene ``UPDATE`` en ``load_run`` ni en
        ``store_visit``): la carga se inserta ya terminada."""
        fila_evento = _filas.fila_evento_bot(evento)
        exigir_tipo(carga, Carga, "carga")
        exigir_tipo(visita, CapturaNueva, "visita")
        if visita.id_carga != carga.id or visita.producto is not None or visita.identificadores:
            raise ValueError("visita: de la carga que se guarda, sin producto nuevo")
        tabla, fila_visita = _filas_b.fila_captura(visita)
        if tabla is not _SV:
            raise ValueError("visita: se esperaba una captura store_visit")
        inicio = _filas_b.fila_carga(carga)

        def tx(c: Connection) -> bool:
            consulta = (
                pg_insert(_B)
                .values(**fila_evento)
                .on_conflict_do_nothing(index_elements=[_B.c.update_id])
                .returning(_B.c.update_id)
            )
            if c.execute(consulta).first() is None:
                return False
            duplicada = (
                c.execute(
                    select(_SV.c.id).where(_SV.c.idempotency_key == fila_visita["idempotency_key"])
                ).first()
                is not None
            )
            reporte = ReporteCarga(
                terminada_en=carga.iniciada_en,
                cargados=int(not duplicada),
                rechazados=0,
                duplicados=int(duplicada),
                rechazados_por_motivo={},
            )
            # Con el ``_insertar`` de la parte B: ``rejected_by_reason`` es jsonb.
            fila_carga = {**inicio, **_filas_b.cambios_reporte(inicio, reporte)}
            _insertar_b(c, tablas_b.load_run, fila_carga)
            if not duplicada:
                # Si un archivo guardó la misma huella entre el SELECT y aquí, no se cae: queda
                # como la del archivo (el conteo de esta carga dice 1 cargada).
                valores = {n: _bind_b(_SV, n, v) for n, v in fila_visita.items()}
                c.execute(
                    pg_insert(_SV)
                    .values(**valores)
                    .on_conflict_do_nothing(index_elements=[_SV.c.idempotency_key])
                )
            return True

        return self._correr(tx)
