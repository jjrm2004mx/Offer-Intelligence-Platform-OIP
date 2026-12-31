"""``RepositorioAdquisicionPostgres`` (CMP-64; CTR-25): TAB-21 a TAB-26 sobre PostgreSQL.

En producción conecta como ``oip_ingesta`` (MIG-0009): ``SELECT, INSERT, UPDATE`` en TAB-21 a
TAB-26 y lo que necesita el cargador de la parte B (T66). ``oip-avisos`` usa solo ``avisos`` y
``marcar_aviso`` (``SELECT, UPDATE`` en TAB-24). Cada método que escribe es una transacción.
Todo error de la base sale por ``traducir_error`` (sin SQL, parámetros, URL ni valores; RNF-8)
y fuera del ``except``, para que no quede encadenado.

Transiciones condicionales (DEC-176): ``tomar`` elige con ``FOR UPDATE SKIP LOCKED`` (dos tomas
simultáneas nunca eligen la misma fila) y ``cerrar`` actualiza con ``WHERE state … AND attempts
= :previos``; si no cambió ninguna fila, la transacción no escribe la bitácora. Los textos se
ordenan con ``COLLATE "C"`` para que el orden sea el mismo que en memoria.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Collection, Iterable, Sequence
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import Connection, Engine, Table, case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError

from oip.adquisicion.equipo import ReporteWorker
from oip.adquisicion.pausas import Consulta, Pausa
from oip.adquisicion.planificador import (
    Catalogo,
    DatosFicha,
    DescubiertoPendiente,
    Trabajo,
)
from oip.adquisicion.reintentos import SiguienteIntento
from oip.adquisicion.tipos import (
    CODIGOS_SIN_CONSULTA,
    MODOS_SIN_TASA,
    PRESUPUESTO_AGOTADO,
    EstadoPagina,
    EstadoTrabajo,
    FuenteDescubrimiento,
    TipoTrabajo,
)
from oip.catalogos import Resultado as ResultadoEvaluacion
from oip.entradas.validacion import url_canonica
from oip.persistencia import tablas as tablas_b
from oip.persistencia.adquisicion import _catalogo, _filas, tablas
from oip.persistencia.adquisicion.protocolo import (
    AvisoAdquisicion,
    ClaseAvisoAdquisicion,
    ConsultaRegistrada,
    Latido,
    PaginaDescubierta,
    ProductoDescubierto,
    Recibo,
)
from oip.persistencia.historico import VENTANA_DIAS, vueltas
from oip.persistencia.repositorios import ErrorRepositorio
from oip.persistencia.repositorios._columnas import Fila, exigir_tipo, instante_utc
from oip.persistencia.repositorios.conexion import traducir_error
from oip.persistencia.vigente import consulta_vigentes

__all__ = ["RepositorioAdquisicionPostgres"]

T = TypeVar("T")

_J, _L, _P = tablas.crawl_job, tablas.crawl_log, tablas.retailer_pause
_N, _R, _H = tablas.acquisition_notice, tablas.worker_receipt, tablas.worker_heartbeat
_DP, _DI = tablas.discovery_page, tablas.discovered_item

_ABIERTOS = (
    EstadoTrabajo.PENDIENTE.value,
    EstadoTrabajo.TOMADO.value,
    EstadoTrabajo.REINTENTO.value,
)
_TOMABLES = (EstadoTrabajo.PENDIENTE.value, EstadoTrabajo.REINTENTO.value)


def _c(columna: Any) -> Any:
    return columna.collate("C")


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


class RepositorioAdquisicionPostgres:
    """Implementación de ``RepositorioAdquisicion`` sobre un ``Engine`` de PostgreSQL."""

    def __init__(self, motor: Engine) -> None:
        if not isinstance(motor, Engine):
            raise TypeError("motor: se esperaba un sqlalchemy.Engine")
        self._motor = motor

    def __repr__(self) -> str:
        return "RepositorioAdquisicionPostgres()"  # sin la URL (RNF-8)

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

    # --- Cola ---------------------------------------------------------------------------

    def crear_trabajos(self, trabajos: Iterable[Trabajo]) -> None:
        filas = [_filas.fila_trabajo(t) for t in trabajos]
        if not filas:
            return

        def tx(c: Connection) -> None:
            for fila in filas:
                c.execute(_J.insert().values(**fila))

        self._correr(tx)

    def leer_trabajo(self, id_: str) -> Trabajo | None:
        exigir_tipo(id_, str, "id_")
        clave = _filas.id_de_trabajo(id_)
        filas = self._correr(lambda c: _leer(c, _J, _J.c.id == clave))
        return _filas.trabajo_de_fila(filas[0]) if filas else None

    def _trabajos(self, condicion: Any) -> tuple[Trabajo, ...]:
        filas = self._correr(lambda c: _leer(c, _J, condicion, orden=(_J.c.id,)))
        return tuple(_filas.trabajo_de_fila(f) for f in sorted(filas, key=lambda f: str(f["id"])))

    def trabajos_abiertos(self) -> tuple[Trabajo, ...]:
        return self._trabajos(_J.c.state.in_(_ABIERTOS))

    def trabajos_creados_desde(self, instante: dt.datetime) -> tuple[Trabajo, ...]:
        return self._trabajos(_J.c.created_at >= instante_utc(instante))

    def tomar(
        self, comercios: Collection[str], ahora: dt.datetime, plazo: dt.datetime
    ) -> Trabajo | None:
        limite = instante_utc(ahora, "ahora")
        plazo = instante_utc(plazo, "plazo")
        permitidos = sorted(set(comercios))
        if not permitidos:
            return None
        turno = func.coalesce(_J.c.next_attempt_at, _J.c.created_at)

        def tx(c: Connection) -> Fila | None:
            elegida = c.execute(
                select(_J.c.id)
                .where(_J.c.state.in_(_TOMABLES), _J.c.retailer.in_(permitidos), turno <= limite)
                .order_by(_J.c.priority.desc(), turno, _J.c.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            ).scalar()
            if elegida is None:
                return None
            fila = c.execute(
                _J.update()
                .where(_J.c.id == elegida, _J.c.state.in_(_TOMABLES))
                .values(state=EstadoTrabajo.TOMADO.value, taken_at=limite, deadline_at=plazo)
                .returning(*_J.c)
            ).first()
            return None if fila is None else dict(fila._mapping)

        fila = self._correr(tx)
        return None if fila is None else _filas.trabajo_de_fila(fila)

    def cerrar(
        self, intentos_previos: int, consulta: ConsultaRegistrada, siguiente: SiguienteIntento
    ) -> bool:
        exigir_tipo(intentos_previos, int, "intentos_previos")
        fila_log = _filas.fila_consulta(consulta)
        cuando = (
            None if siguiente.cuando is None else instante_utc(siguiente.cuando, "siguiente.cuando")
        )
        estado = EstadoTrabajo(siguiente.estado).value

        def tx(c: Connection) -> bool:
            cambio = c.execute(
                _J.update()
                .where(
                    _J.c.id == fila_log["crawl_job_id"],
                    _J.c.state.in_(_ABIERTOS),
                    _J.c.attempts == intentos_previos,
                )
                .values(
                    state=estado,
                    attempts=_J.c.attempts + 1,
                    next_attempt_at=cuando,
                    taken_at=None,
                    deadline_at=None,
                )
            )
            if cambio.rowcount != 1:
                return False
            c.execute(_L.insert().values(**fila_log))
            return True

        return self._correr(tx)

    def barrer(self, ahora: dt.datetime) -> int:
        limite = instante_utc(ahora, "ahora")

        def tx(c: Connection) -> int:
            return c.execute(
                _J.update()
                .where(_J.c.state == EstadoTrabajo.TOMADO.value, _J.c.deadline_at <= limite)
                .values(state=EstadoTrabajo.PENDIENTE.value, taken_at=None, deadline_at=None)
            ).rowcount

        return self._correr(tx)

    # --- Bitácora -----------------------------------------------------------------------

    def consultas(
        self, comercio: str, desde: dt.datetime, hasta: dt.datetime
    ) -> tuple[Consulta, ...]:
        exigir_tipo(comercio, str, "comercio")
        inicio, fin = instante_utc(desde, "desde"), instante_utc(hasta, "hasta")
        filas = self._correr(
            lambda c: _leer(
                c,
                _L,
                _L.c.retailer == comercio,
                _L.c.at >= inicio,
                _L.c.at <= fin,
                _L.c.error_code.is_(None) | _L.c.error_code.not_in(sorted(CODIGOS_SIN_CONSULTA)),
                _L.c.access_mode.is_(None) | _L.c.access_mode.not_in(sorted(MODOS_SIN_TASA)),
                orden=(_L.c.at, _L.c.id),
            )
        )
        return tuple(_filas.consulta_de_fila(f) for f in filas)

    def sin_presupuesto(self, desde: dt.datetime, hasta: dt.datetime) -> frozenset[tuple[str, str]]:
        inicio, fin = instante_utc(desde, "desde"), instante_utc(hasta, "hasta")
        filas = self._correr(
            lambda c: _leer(
                c,
                _L,
                _L.c.error_code == PRESUPUESTO_AGOTADO,
                _L.c.at >= inicio,
                _L.c.at <= fin,
                orden=(_L.c.at, _L.c.id),
            )
        )
        return frozenset((f["retailer"], str(f["crawl_job_id"])) for f in filas)

    # --- Pausas y avisos ----------------------------------------------------------------

    def pausas(self, comercio: str | None = None) -> tuple[Pausa, ...]:
        condiciones = []
        if comercio is not None:
            exigir_tipo(comercio, str, "comercio")
            condiciones.append(_P.c.retailer == comercio)
        filas = self._correr(
            lambda c: _leer(c, _P, *condiciones, orden=(_c(_P.c.retailer), _P.c.started_at))
        )
        return tuple(_filas.pausa_de_fila(f) for f in filas)

    def guardar_pausa(self, pausa: Pausa, aviso: AvisoAdquisicion | None = None) -> None:
        fila = _filas.fila_pausa(pausa)
        fila_aviso = None if aviso is None else _filas.fila_aviso(aviso)

        def tx(c: Connection) -> None:
            _guardar(c, _P, fila)
            if fila_aviso is not None:
                c.execute(_N.insert().values(**fila_aviso))

        self._correr(tx)

    def avisar(self, aviso: AvisoAdquisicion) -> None:
        fila = _filas.fila_aviso(aviso)
        self._correr(lambda c: c.execute(_N.insert().values(**fila)))

    def avisos(
        self, *, clase: ClaseAvisoAdquisicion | None = None, pendientes: bool = False
    ) -> tuple[AvisoAdquisicion, ...]:
        condiciones = []
        if clase is not None:
            condiciones.append(_N.c.kind == ClaseAvisoAdquisicion(clase).value)
        if pendientes:
            condiciones.append(_N.c.alert_id.is_(None))
        filas = self._correr(lambda c: _leer(c, _N, *condiciones, orden=(_N.c.raised_at, _N.c.id)))
        return tuple(_filas.aviso_de_fila(f) for f in filas)

    def marcar_aviso(self, id_: UUID, aviso: UUID) -> bool:
        exigir_tipo(id_, UUID, "id_")
        exigir_tipo(aviso, UUID, "aviso")
        return self._correr(
            lambda c: (
                c.execute(
                    _N.update()
                    .where(_N.c.id == id_, _N.c.alert_id.is_(None))
                    .values(alert_id=aviso)
                ).rowcount
                == 1
            )
        )

    # --- Latido y recibos ---------------------------------------------------------------

    def latido(self, latido: Latido) -> None:
        fila = _filas.fila_latido(latido)
        self._correr(lambda c: _guardar(c, _H, fila))

    def ultimo_latido(self, *, aceptado: bool) -> Latido | None:
        exigir_tipo(aceptado, bool, "aceptado")
        filas = self._correr(lambda c: _leer(c, _H, _H.c.accepted.is_(aceptado)))
        return _filas.latido_de_fila(filas[0]) if filas else None

    def guardar_reporte(self, reporte: ReporteWorker) -> None:
        fila = _filas.fila_reporte(reporte)
        self._correr(lambda c: _guardar(c, tablas.worker_report, fila))

    def guardar_recibo(self, recibo: Recibo) -> None:
        fila = _filas.fila_recibo(recibo)
        self._correr(lambda c: c.execute(_R.insert().values(**fila)))

    def recibos(self, trabajo: str) -> tuple[Recibo, ...]:
        exigir_tipo(trabajo, str, "trabajo")
        clave = _filas.id_de_trabajo(trabajo)
        filas = self._correr(
            lambda c: _leer(c, _R, _R.c.crawl_job_id == clave, orden=(_c(_R.c.idempotency_key),))
        )
        return tuple(_filas.recibo_de_fila(f) for f in filas)

    # --- Descubiertos ---------------------------------------------------------------------

    def guardar_descubrimiento(
        self,
        pagina: PaginaDescubierta,
        productos: Sequence[ProductoDescubierto],
        *,
        consulta: ConsultaRegistrada | None = None,
        aviso: AvisoAdquisicion | None = None,
    ) -> bool:
        fila_pagina = _filas.fila_pagina(pagina)
        nuevas = [_filas.fila_producto(p) for p in productos]
        fila_log = None if consulta is None else _filas.fila_consulta(consulta)
        fila_aviso = None if aviso is None else _filas.fila_aviso(aviso)

        def tx(c: Connection) -> bool:
            insertada = c.execute(
                pg_insert(_DP)
                .values(**fila_pagina)
                .on_conflict_do_nothing(index_elements=["idempotency_key"])
                .returning(_DP.c.id)
            ).first()
            if insertada is None:
                return False
            for nueva in nuevas:
                consulta_ = pg_insert(_DI).values(**nueva)
                e = consulta_.excluded
                mas_reciente = e.last_seen_at >= _DI.c.last_seen_at
                cambios: dict[str, Any] = {
                    "times_seen": _DI.c.times_seen + 1,
                    "first_seen_at": func.least(_DI.c.first_seen_at, e.first_seen_at),
                    "last_seen_at": func.greatest(_DI.c.last_seen_at, e.last_seen_at),
                }
                for columna in _filas.COLUMNAS_ULTIMA_VISTA:
                    cambios[columna] = case((mas_reciente, e[columna]), else_=_DI.c[columna])
                c.execute(
                    consulta_.on_conflict_do_update(
                        index_elements=["retailer", "item_id", "store_code"], set_=cambios
                    )
                )
            if fila_log is not None:
                c.execute(_L.insert().values(**fila_log))
            if fila_aviso is not None:
                c.execute(_N.insert().values(**fila_aviso))
            return True

        return self._correr(tx)

    def pagina_descubierta(self, clave: str) -> PaginaDescubierta | None:
        exigir_tipo(clave, str, "clave")
        filas = self._correr(lambda c: _leer(c, _DP, _DP.c.idempotency_key == clave))
        return _filas.pagina_de_fila(filas[0]) if filas else None

    def descubiertos_ya_vistos(self, comercio: str, tienda: str, items: Iterable[str]) -> int:
        exigir_tipo(comercio, str, "comercio")
        exigir_tipo(tienda, str, "tienda")
        unicos = sorted(set(items))
        if not unicos:
            return 0
        return self._correr(
            lambda c: c.execute(
                select(func.count())
                .select_from(_DI)
                .where(
                    _DI.c.retailer == comercio,
                    _DI.c.store_code == tienda,
                    _DI.c.item_id.in_(unicos),
                )
            ).scalar_one()
        )

    def categorias_descubiertas(
        self, comercio: str, tienda: str, items: Iterable[str]
    ) -> dict[str, str]:
        exigir_tipo(comercio, str, "comercio")
        exigir_tipo(tienda, str, "tienda")
        unicos = sorted(set(items))
        if not unicos:
            return {}
        filas = self._correr(
            lambda c: c.execute(
                select(_DI.c.item_id, _DI.c.oip_category).where(
                    _DI.c.retailer == comercio,
                    _DI.c.store_code == tienda,
                    _DI.c.item_id.in_(unicos),
                    _DI.c.oip_category.is_not(None),
                )
            ).all()
        )
        return {f.item_id: f.oip_category for f in filas}

    def descubiertos_pendientes(self) -> tuple[DescubiertoPendiente, ...]:
        def tx(c: Connection) -> tuple[list[Fila], list[Fila]]:
            descubiertos = _leer(
                c,
                _DI,
                _DI.c.price_was > _DI.c.price_current,
                _DI.c.listing_id.is_(None),
            )
            hechos = [
                dict(r._mapping)
                for r in c.execute(
                    select(_J.c.retailer, _J.c.target, _J.c.kind, _J.c.state)
                    .where(
                        _J.c.kind == TipoTrabajo.TRACK.value,
                        _J.c.state == EstadoTrabajo.HECHO.value,
                        _J.c.target.in_(select(_DI.c.url).where(_DI.c.listing_id.is_(None))),
                    )
                    .distinct()
                )
            ]
            return descubiertos, hechos

        descubiertos, hechos = self._correr(tx)
        return _catalogo.pendientes(descubiertos, hechos)

    def enlazar_descubiertos(self, comercio: str) -> int:
        exigir_tipo(comercio, str, "comercio")
        li = tablas_b.listing

        def tx(c: Connection) -> int:
            sueltos = c.execute(
                select(_DI.c.item_id, _DI.c.store_code, _DI.c.url).where(
                    _DI.c.retailer == comercio, _DI.c.listing_id.is_(None)
                )
            ).all()
            if not sueltos:
                return 0
            # La publicación guarda la URL canónica de B (`url_canonica`: sin "www.");
            # lo descubierto guarda la del comercio. Se comparan canonizadas.
            publicaciones = {
                (f.canonical_url, f.store_code): f.id
                for f in c.execute(
                    select(li.c.id, li.c.canonical_url, li.c.store_code).where(
                        li.c.retailer_code == comercio
                    )
                )
            }
            ligadas = 0
            for item, tienda, url in sueltos:
                publicacion = publicaciones.get((url_canonica(url), tienda))
                if publicacion is None:
                    continue
                ligadas += c.execute(
                    _DI.update()
                    .where(
                        _DI.c.retailer == comercio,
                        _DI.c.item_id == item,
                        _DI.c.store_code == tienda,
                        _DI.c.listing_id.is_(None),
                    )
                    .values(listing_id=publicacion)
                ).rowcount
            return ligadas

        return self._correr(tx)

    # --- Parte B ------------------------------------------------------------------------

    def catalogo(self, ahora: dt.datetime) -> Catalogo:
        limite = instante_utc(ahora, "ahora")
        li, po = tablas_b.listing, tablas_b.price_observation
        al = tablas_b.amazon_listing_observation

        def tx(c: Connection) -> tuple[Any, ...]:
            publicaciones = [
                dict(r._mapping)
                for r in c.execute(
                    select(
                        li.c.id,
                        li.c.product_id,
                        li.c.retailer_code,
                        li.c.canonical_url,
                        li.c.store_code,
                        li.c.first_seen_at,
                    ).where(li.c.first_seen_at <= limite)
                )
            ]
            precios = [
                dict(r._mapping)
                for r in c.execute(
                    select(
                        po.c.listing_id,
                        po.c.product_id,
                        func.max(po.c.observed_at).label("observed_at"),
                        po.c.identification,
                    )
                    .where(po.c.observed_at <= limite)
                    .group_by(po.c.listing_id, po.c.product_id, po.c.identification)
                )
            ]
            fichas = [
                dict(r._mapping)
                for r in c.execute(
                    select(al.c.product_id, func.max(al.c.observed_at).label("observed_at"))
                    .where(al.c.observed_at <= limite)
                    .group_by(al.c.product_id)
                )
            ]
            e = tablas_b.evaluation
            abiertas = set(
                c.execute(
                    select(e.c.listing_id).where(
                        e.c.id.in_(
                            consulta_vigentes(
                                limite, resultados={ResultadoEvaluacion.NIVEL_ASIGNADO}
                            ).order_by(None)
                        )
                    )
                ).scalars()
            )
            pr = tablas_b.product
            categorias = {r.id: r.category for r in c.execute(select(pr.c.id, pr.c.category))}
            paginas = [
                dict(r._mapping)
                for r in c.execute(
                    select(
                        _DP.c.retailer,
                        _DP.c.oip_category,
                        func.max(_DP.c.seen_at).label("seen_at"),
                    )
                    .where(
                        _DP.c.source == FuenteDescubrimiento.NAVEGADOR.value,
                        _DP.c.state == EstadoPagina.OK.value,
                        _DP.c.oip_category.is_not(None),
                        _DP.c.seen_at <= limite,
                    )
                    .group_by(_DP.c.retailer, _DP.c.oip_category)
                )
            ]
            leidas = [
                dict(r._mapping)
                for r in c.execute(
                    select(
                        _DP.c.retailer, _DP.c.category, _DP.c.nao, _DP.c.state, _DP.c.seen_at
                    ).where(
                        _DP.c.seen_at >= limite - dt.timedelta(days=VENTANA_DIAS),
                        _DP.c.seen_at <= limite,
                    )
                )
            ]
            return publicaciones, precios, fichas, abiertas, categorias, paginas, leidas

        publicaciones, precios, fichas, abiertas, categorias, paginas, leidas = self._correr(tx)
        return _catalogo.armar(
            publicaciones,
            precios,
            fichas,
            categorias=categorias,
            abiertas=abiertas,
            descubiertos=self.descubiertos_pendientes(),
            vueltas=vueltas(leidas, limite),
            paginas=paginas,
        )

    def datos_ficha(self, producto: UUID, comercio: str, metodo: str) -> DatosFicha | None:
        exigir_tipo(producto, UUID, "producto")
        exigir_tipo(comercio, str, "comercio")
        exigir_tipo(metodo, str, "metodo")
        pr, pi = tablas_b.product, tablas_b.product_identifier
        li, po = tablas_b.listing, tablas_b.price_observation

        def tx(c: Connection) -> tuple[Any, ...]:
            def leer(consulta: Any) -> list[Fila]:
                return [dict(r._mapping) for r in c.execute(consulta)]

            return (
                leer(select(pr).where(pr.c.id == producto)),
                leer(select(pi).where(pi.c.product_id == producto)),
                leer(select(li).where(li.c.product_id == producto)),
                leer(
                    select(
                        po.c.listing_id,
                        po.c.category,
                        po.c.extraction_method,
                        func.max(po.c.observed_at).label("observed_at"),
                    )
                    .where(po.c.product_id == producto)
                    .group_by(po.c.listing_id, po.c.category, po.c.extraction_method)
                ),
            )

        filas, identificadores, publicaciones, precios = self._correr(tx)
        if not filas:
            return None
        return _catalogo.ficha(filas[0], identificadores, publicaciones, precios, comercio, metodo)
