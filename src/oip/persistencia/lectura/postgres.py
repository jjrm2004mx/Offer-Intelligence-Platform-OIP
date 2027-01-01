"""``ConsultasLecturaPostgres`` (CMP-32): el puerto de lectura sobre PostgreSQL.

Misma semántica que ``ConsultasLecturaMemoria`` (la comprueba la batería de contrato
``tests/test_lectura_contrato.py``). SQLAlchemy 2 Core, sin ORM y con parámetros enlazados
siempre. Cada método público abre su propia transacción, ejecuta ``SET TRANSACTION READ ONLY``
como primera sentencia y la cierra; no guarda estado entre llamadas. Un error de la base sale
traducido con ``traducir_error`` (sin SQL, URL ni valores). La vigente sale de
``consulta_vigentes`` (CMP-25) y el detalle se reconstruye con ``evaluacion_de_filas``.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, Literal, TypeVar
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import (
    ColumnElement,
    Engine,
    Integer,
    Select,
    Text,
    and_,
    case,
    cast,
    func,
    literal,
    literal_column,
    or_,
    select,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB, distinct_on
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from oip.adquisicion.equipo import ReporteWorker
from oip.adquisicion.tipos import PRESUPUESTO_AGOTADO
from oip.catalogos import Canal, EstadoCanal, Motivo, Nivel, Resultado
from oip.configuracion import ConfiguracionVersionada
from oip.evaluacion.contexto import RegistroEvaluacion
from oip.lectura import textos
from oip.lectura.filtros import (
    CLAVES_ARTICULOS,
    CLAVES_EVALUACIONES,
    CLAVES_REVISION,
    FiltroArticulos,
    FiltroCargas,
    FiltroEvaluaciones,
    FiltroRevision,
    FiltroSolicitudes,
    Orden,
    codificar_cursor,
    leer_cursor,
    lista_de_comercios,
    validar_serie,
)
from oip.lectura.filtros import Pagina as PedidoDePagina
from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje
from oip.lectura.modelos import (
    AvisoDeTiendaLeido,
    AvisoNoEntregado,
    CanalLeido,
    CapturasArticulo,
    Compras,
    DescubiertoLeido,
    DetalleArticulo,
    DetalleCarga,
    DetalleEvaluacion,
    DetalleSolicitud,
    EvaluacionDeCarga,
    FilaArticulo,
    FilaCarga,
    FilaEvaluacion,
    FilaRechazo,
    FilaRevision,
    FilaSolicitud,
    Hoy,
    NoConvienen,
    ObservacionUsadaLeida,
    Pagina,
    PuntoAmazon,
    ReferenciasLeidas,
    ResultadoRealLeido,
    Resumen,
    SerieDisponibilidad,
    SeriePrecios,
    TiendaLeida,
    VersionConfiguracionLeida,
    Viajes,
)
from oip.lectura.puerto import DemasiadasFilas
from oip.persistencia import tablas
from oip.persistencia.adquisicion import tablas as tablas_a
from oip.persistencia.adquisicion._filas import reporte_de_fila
from oip.persistencia.avisos import tablas as tablas_avisos
from oip.persistencia.compras import tablas as tablas_compras
from oip.persistencia.historico import (
    VENTANA_DIAS,
    dias_de_vigencia,
    paso_a_historico,
    publicaciones_historicas,
    vueltas,
)
from oip.persistencia.lectura import _avisos, _solicitudes
from oip.persistencia.lectura._compras import armar_compras
from oip.persistencia.lectura._hoy import (
    EN_CONTRA,
    armar_hoy,
    contar_motivos,
    contar_niveles,
    inicio_del_dia,
)
from oip.persistencia.lectura._registros import armar_resultados_reales, armar_tiendas
from oip.persistencia.lectura.memoria import (
    _codigo,
    _codigos,
    _con_zona,
    _enlace,
    _entero,
    _json,
    _monto,
    _MotorArticulos,
    _nombre,
    _porcentaje,
    _referencias,
    _uuid,
    tope_de_serie,
    ultimo_tipo_de_cambio,
)
from oip.persistencia.locales import tablas as tablas_locales
from oip.persistencia.repositorios._evaluaciones import evaluacion_de_filas
from oip.persistencia.repositorios._tipos import ErrorRepositorio, RegistroRechazo
from oip.persistencia.repositorios.conexion import crear_motor, traducir_error, url_de_conexion
from oip.persistencia.repositorios.postgres import _leer, _una
from oip.persistencia.vigente import consulta_vigentes

__all__ = [
    "ARCHIVO_SECRETO_LECTURA",
    "CONEXIONES_LECTURA",
    "VARIABLE_URL_LECTURA",
    "ConsultasLecturaPostgres",
    "crear_motor_lectura",
]

#: Variable de entorno con la URL de la base de lectura **sin** contraseña (design.md §5).
VARIABLE_URL_LECTURA = "OIP_LECTURA_DATABASE_URL"
#: Archivo del ``podman secret`` con la contraseña del rol ``oip_lector`` (design.md §5).
ARCHIVO_SECRETO_LECTURA = Path("/run/secrets/oip_lector_password")
#: Conexiones del tablero a la vez: una menos de las que admite ``oip_lector`` (CTR-15), para poder
#: revisar el servicio a mano. Con muchas pestañas abiertas de golpe, las páginas de más esperan su
#: turno (cada lectura dura milisegundos) en vez de dar error.
CONEXIONES_LECTURA = 4

T = TypeVar("T")
Fila = Mapping[str, Any]

_E = tablas.evaluation
_K = tablas.evaluation_channel
_L = tablas.listing
_P = tablas.product
_O = tablas.price_observation
_C = tablas.load_run
_R = tablas.load_rejection
_V = tablas.config_version
_D = tablas.availability_observation
_A = tablas.amazon_listing_observation
_I = tablas.product_identifier
_N = tablas.local_demand
_CP = tablas.local_comparable
_LP = tablas_locales.local_price
_ES = tablas.local_estimate
_MS = tablas.msrp_capture
_RR = tablas.opportunity_outcome
_SV = tablas.store_visit
_AV = tablas_avisos.alert
_AD = tablas_avisos.alert_decision
_TS = tablas_avisos.trip_state
_TR = tablas_avisos.trip
_SN = tablas_avisos.store_notice
_RANGO_NIVEL = {nivel.value: posicion for posicion, nivel in enumerate(Nivel)}
_RECHAZADA = Resultado.RECHAZADA_VALIDACION.value
_AMAZON = Canal.AMAZON.value
_LOCAL = Canal.LOCAL.value


def crear_motor_lectura(
    entorno: Mapping[str, str] | None = None, *, archivo_secreto: Path = ARCHIVO_SECRETO_LECTURA
) -> Engine:
    """El motor de la lectura: ``OIP_LECTURA_DATABASE_URL`` (sin contraseña) y la contraseña del
    secreto ``oip_lector_password`` (``archivo_secreto``), con ``CONEXIONES_LECTURA`` a lo más."""
    url = url_de_conexion(entorno, archivo_secreto=archivo_secreto, variable=VARIABLE_URL_LECTURA)
    return crear_motor(url, conexiones=CONEXIONES_LECTURA)


def _rango_de_nivel(columna: ColumnElement[Any]) -> ColumnElement[Any]:
    """La posición del nivel en ``Nivel`` (el más alto primero); sin nivel, nulo."""
    return case(_RANGO_NIVEL, value=columna)


def _planas(tabla: Any, prefijo: str = "") -> list[Any]:
    """Las columnas de ``tabla`` que no son ``jsonb`` (la lista no necesita el contenido de
    ``input_snapshot`` ni de las demás), con ``prefijo`` en su nombre."""
    return [c.label(prefijo + c.name) for c in tabla.columns if not isinstance(c.type, JSONB)]


def _con(fila: Fila, prefijo: str) -> dict[str, Any]:
    """Las columnas de ``fila`` que empiezan con ``prefijo``, sin él."""
    largo = len(prefijo)
    return {k[largo:]: v for k, v in fila.items() if k.startswith(prefijo)}


def _filas(c: Connection, consulta: Select[Any]) -> list[dict[str, Any]]:
    return [dict(r) for r in c.execute(consulta).mappings()]


def _rango_de_serie(
    tabla: Any, desde: datetime | None, hasta: datetime | None, al: datetime
) -> list[ColumnElement[bool]]:
    """``observed_at`` desde ``desde`` (si viene) hasta ``hasta`` sin pasar de ``al``."""
    condiciones = [tabla.c.observed_at <= tope_de_serie(hasta, al)]
    if desde is not None:
        condiciones.append(tabla.c.observed_at >= desde)
    return condiciones


def _gtin(id_producto: Any) -> Any:
    """El código de barras (GTIN) del producto, el menor si tiene varios (DEC-357)."""
    return (
        select(func.min(_I.c.value))
        .where(_I.c.product_id == id_producto, _I.c.kind == "gtin")
        .scalar_subquery()
    )


class _Fuentes:
    """Las tablas que une una lista de evaluaciones a un instante: ``evaluation`` con su
    publicación, su producto, la oferta (la fila de ``price_observation`` de menor
    ``observed_at`` de su ``observation_id`` y solo si ya había ocurrido a ``al``), los dos
    canales y el canal del nivel (el del aviso; sin aviso, el elegido)."""

    def __init__(self, al: datetime) -> None:
        self.amazon = _K.alias("canal_amazon")
        self.local = _K.alias("canal_local")
        self.del_nivel = _K.alias("del_nivel")
        # Si el menor ``observed_at`` es posterior a ``al``, todos lo son: sin fila.
        self.oferta = (
            select(_O.c.observed_at, _O.c.price, _O.c.title, _O.c.was_price)
            .where(_O.c.observation_id == _E.c.offer_observation_id, _O.c.observed_at <= al)
            .order_by(_O.c.observed_at)
            .limit(1)
            .lateral("oferta")
        )
        # DEC-356: la publicación de Amazon de la ficha más reciente del producto a ``al``.
        publicacion_amazon = _L.alias("publicacion_amazon")
        self.amazon_enlace = (
            select(publicacion_amazon.c.canonical_url)
            .select_from(_A.join(publicacion_amazon, publicacion_amazon.c.id == _A.c.listing_id))
            .where(_A.c.product_id == _E.c.product_id, _A.c.observed_at <= al)
            .order_by(_A.c.observed_at.desc())
            .limit(1)
            .lateral("amazon_enlace")
        )
        self.union = (
            _E.join(_L, _L.c.id == _E.c.listing_id)
            .join(_P, _P.c.id == _E.c.product_id)
            .outerjoin(self.oferta, true())
            .outerjoin(self.amazon_enlace, true())
            .outerjoin(
                self.amazon,
                and_(self.amazon.c.evaluation_id == _E.c.id, self.amazon.c.channel == _AMAZON),
            )
            .outerjoin(
                self.local,
                and_(self.local.c.evaluation_id == _E.c.id, self.local.c.channel == _LOCAL),
            )
            .outerjoin(
                self.del_nivel,
                and_(
                    self.del_nivel.c.evaluation_id == _E.c.id,
                    self.del_nivel.c.channel
                    == func.coalesce(_E.c.alert_channel, _E.c.chosen_channel),
                ),
            )
        )

    def columnas(self) -> list[Any]:
        return [
            *_planas(_E, "e_"),
            _L.c.retailer_code.label("l_retailer_code"),
            _L.c.store_code.label("l_store_code"),
            _L.c.canonical_url.label("l_canonical_url"),
            _P.c.brand.label("p_brand"),
            _P.c.model.label("p_model"),
            _P.c.category.label("p_category"),
            self.oferta.c.observed_at.label("o_observed_at"),
            self.oferta.c.price.label("o_price"),
            self.oferta.c.title.label("o_title"),
            self.oferta.c.was_price.label("o_was_price"),
            self.amazon_enlace.c.canonical_url.label("x_amazon_url"),
            _gtin(_E.c.product_id).label("x_gtin"),
            *_planas(self.amazon, "am_"),
            *_planas(self.local, "lo_"),
        ]


def _ordenar(
    consulta: Select[Any], orden: Orden, columnas: Mapping[str, ColumnElement[Any]]
) -> Select[Any]:
    """Orden por las claves ya validadas (solo las de ``columnas``), con los nulos al final en
    los dos sentidos y ``evaluation.id`` al final."""
    criterios = [
        (columnas[clave].desc() if descendente else columnas[clave].asc()).nulls_last()
        for clave, descendente in orden.claves
    ]
    return consulta.order_by(*criterios, _E.c.id.asc())


class ConsultasLecturaPostgres:
    """Implementa ``ConsultasLectura`` sobre un ``Engine`` de PostgreSQL. ``config`` es la
    configuración activa (PAR-02 da los comercios válidos de los filtros) y ``zona`` la de PAR-01
    (nombre IANA o ``tzinfo``) para el texto de las fechas."""

    def __init__(self, motor: Engine, config: ConfiguracionVersionada, zona: str | tzinfo) -> None:
        if not isinstance(motor, Engine):
            raise TypeError("motor: se esperaba un sqlalchemy.Engine")
        self._motor = motor
        self._config = config
        self._zona = ZoneInfo(zona) if isinstance(zona, str) else zona

    def __repr__(self) -> str:
        return "ConsultasLecturaPostgres()"  # sin la URL (RNF-8)

    def usar_configuracion(self, config: ConfiguracionVersionada) -> None:
        """La configuración que sigue activa desde ahora (DEC-361): cada lectura toma la de ese
        momento, sin reiniciar el servicio."""
        self._config = config

    def cerrar(self) -> None:
        """Cierra las conexiones del motor."""
        self._motor.dispose()

    def _correr(self, funcion: Callable[[Connection], T]) -> T:
        """Corre ``funcion`` en una transacción de solo lectura; traduce el error **fuera** del
        ``except`` para que no quede encadenado el error original."""
        traducido: ErrorRepositorio | None = None
        try:
            with self._motor.begin() as conexion:
                conexion.execute(text("SET TRANSACTION READ ONLY"))
                return funcion(conexion)
        except SQLAlchemyError as error:
            traducido = traducir_error(error)
        raise traducido

    # --- Evaluaciones ---------------------------------------------------------------------

    def _historicas(self, al: datetime) -> list[UUID]:
        """Las publicaciones que ya no aparecen en las ofertas (DEC-385)."""
        di, dp = tablas_a.discovered_item, tablas_a.discovery_page
        dias = dias_de_vigencia(self._config.contenido)
        zona = ZoneInfo(self._config.contenido.general.timezone)

        def tx(c: Connection) -> list[UUID]:
            ligados = _filas(c, select(*di.c).where(di.c.listing_id.is_not(None)))
            if not ligados:
                return []
            paginas = _filas(
                c,
                select(dp.c.retailer, dp.c.category, dp.c.nao, dp.c.state, dp.c.seen_at).where(
                    dp.c.seen_at >= al - timedelta(days=VENTANA_DIAS), dp.c.seen_at <= al
                ),
            )
            precios = c.execute(
                select(_O.c.listing_id, _O.c.observed_at).where(
                    _O.c.observed_at >= al - timedelta(days=dias), _O.c.observed_at <= al
                )
            ).all()
            return list(
                publicaciones_historicas(
                    ligados, [(p[0], p[1]) for p in precios], paginas, al, dias, zona
                )
            )

        return self._correr(tx)

    def _activas(self, al: datetime, resultados: Any) -> Select[Any]:
        """``consulta_vigentes`` sin las publicaciones que pasaron a histórico."""
        fuera = select(_E.c.id).where(_E.c.listing_id.in_(self._historicas(al)))
        vigentes = consulta_vigentes(al, resultados=resultados).subquery()
        return select(vigentes.c.id).where(vigentes.c.id.not_in(fuera))

    def resumen(self, al: datetime) -> Resumen:
        al = _con_zona(al, "al")
        primeras = select(
            func.coalesce(func.sum(_C.c.loaded), 0), func.coalesce(func.sum(_C.c.rejected), 0)
        ).where(_C.c.started_at <= al)
        evaluadas = (
            select(func.count())
            .select_from(_E)
            .where(
                _E.c.evaluated_at <= al,
                _E.c.result != _RECHAZADA,
                _E.c.previous_evaluation_id.is_(None),
            )
        )
        niveles = select(_E.c.alert_level).where(
            _E.c.id.in_(self._activas(al, {Resultado.NIVEL_ASIGNADO}))
        )
        ofertas = (
            select(func.min(_O.c.observed_at).label("primera"))
            .group_by(_O.c.observation_id)
            .having(func.min(_O.c.observed_at) <= al)
            .subquery()
        )
        ultimo = select(func.max(ofertas.c.primera))

        def tx(c: Connection) -> tuple[Any, ...]:
            cargados, rechazados = c.execute(primeras).one()
            return (
                int(cargados),
                int(rechazados),
                c.execute(evaluadas).scalar_one(),
                c.execute(niveles).scalars().all(),
                c.execute(ultimo).scalar_one(),
            )

        cargados, rechazados, n_evaluadas, abiertas, ultimo_dato = self._correr(tx)
        return Resumen(
            cargados=cargados,
            rechazados=rechazados,
            evaluadas=n_evaluadas,
            abiertas=len(abiertas),
            ultimo_dato=None if ultimo_dato is None else self._momento(ultimo_dato, al),
            por_nivel=contar_niveles(abiertas),
        )

    def no_convienen(self, al: datetime) -> NoConvienen:
        al = _con_zona(al, "al")
        consulta = (
            select(_E.c.result, _E.c.reasons, func.count())
            .where(_E.c.id.in_(self._activas(al, EN_CONTRA)))
            .group_by(_E.c.result, _E.c.reasons)
        )
        filas = self._correr(lambda c: c.execute(consulta).all())
        return contar_motivos((f[0], f[1], f[2]) for f in filas)

    def reporte_worker(self) -> ReporteWorker | None:
        filas = self._correr(lambda c: _filas(c, select(tablas_a.worker_report)))
        return reporte_de_fila(filas[0]) if filas else None

    def hoy(self, al: datetime) -> Hoy:
        al = _con_zona(al, "al")
        cfg = self._config.contenido
        inicio = inicio_del_dia(al, cfg)
        cj, di, dp = tablas_a.crawl_job, tablas_a.discovered_item, tablas_a.discovery_page
        hb, rp = tablas_a.worker_heartbeat, tablas_a.retailer_pause
        cl = tablas_a.crawl_log
        elegido = _K.alias("elegido")
        abiertas = (
            select(_E.c.id, _E.c.alert_level, elegido.c.total_profit)
            .select_from(
                _E.outerjoin(
                    elegido,
                    and_(
                        elegido.c.evaluation_id == _E.c.id,
                        elegido.c.channel == _E.c.chosen_channel,
                    ),
                )
            )
            .where(_E.c.id.in_(self._activas(al, {Resultado.NIVEL_ASIGNADO})))
        )
        revision = select(func.count()).select_from(
            self._activas(al, {Resultado.REVISION_MANUAL}).subquery()
        )
        activa = (
            select(_V.c.id, _V.c.version, _V.c.sha256, _V.c.loaded_at)
            .where(_V.c.loaded_at <= al)
            .order_by(_V.c.loaded_at.desc(), _V.c.id.desc())
            .limit(1)
        )

        def tx(c: Connection) -> Hoy:
            def uno(consulta: Select[Any]) -> Any:
                return c.execute(consulta).scalar_one()

            version = c.execute(activa).mappings().first()
            return armar_hoy(
                al=al,
                cfg=cfg,
                momento=lambda m: self._momento(m, al),
                abiertas=[(f[0], f[1], f[2]) for f in c.execute(abiertas)],
                en_revision=uno(revision),
                descubiertos_hoy=uno(
                    select(func.count())
                    .select_from(di)
                    .where(di.c.last_seen_at >= inicio, di.c.last_seen_at <= al)
                    .where(di.c.passes_prefilter)
                ),
                ultima_pagina=uno(select(func.max(dp.c.received_at)).where(dp.c.received_at <= al)),
                ultimo_dato=uno(select(func.max(_O.c.observed_at)).where(_O.c.observed_at <= al)),
                worker_visto=uno(
                    select(func.max(hb.c.seen_at)).where(hb.c.accepted, hb.c.seen_at <= al)
                ),
                trabajos=_filas(
                    c,
                    select(cj.c.retailer, cj.c.kind, cj.c.target, cj.c.query, cj.c.extra).where(
                        cj.c.created_at >= inicio, cj.c.created_at <= al
                    ),
                ),
                agotados=set(
                    c.execute(
                        select(cl.c.retailer)
                        .distinct()
                        .where(
                            cl.c.error_code == PRESUPUESTO_AGOTADO,
                            cl.c.at >= inicio,
                            cl.c.at <= al,
                        )
                    ).scalars()
                ),
                pausas=_filas(c, select(*rp.c).where(rp.c.started_at <= al)),
                configuracion=None if version is None else self._leida(dict(version), al),
            )

        return self._correr(tx)

    def evaluaciones(
        self, filtro: FiltroEvaluaciones, orden: Orden, pagina: PedidoDePagina, al: datetime
    ) -> Pagina[FilaEvaluacion]:
        al = _con_zona(al, "al")
        consulta = self._consulta_evaluaciones(filtro, orden, al)
        inicio = self._inicio(pagina, al)

        def tx(c: Connection) -> list[FilaEvaluacion]:
            filas = c.execute(consulta.offset(inicio).limit(pagina.limite + 1)).mappings().all()
            return self._con_viaje_y_aviso(c, [self._fila_evaluacion(f, al) for f in filas], al)

        return self._pagina(self._correr(tx), pagina, al, inicio)

    def evaluaciones_todas(
        self, filtro: FiltroEvaluaciones, orden: Orden, al: datetime, maximo: int
    ) -> tuple[FilaEvaluacion, ...]:
        al = _con_zona(al, "al")
        if not isinstance(maximo, int) or isinstance(maximo, bool) or maximo < 1:
            raise ValueError("maximo: se esperaba un entero positivo")
        consulta = self._consulta_evaluaciones(filtro, orden, al)

        def tx(c: Connection) -> list[FilaEvaluacion] | None:
            filas = c.execute(consulta.limit(maximo + 1)).mappings().all()
            if len(filas) > maximo:
                return None
            return self._con_viaje_y_aviso(c, [self._fila_evaluacion(f, al) for f in filas], al)

        leidas = self._correr(tx)
        if leidas is None:
            raise DemasiadasFilas
        return tuple(leidas)

    def _consulta_evaluaciones(
        self, filtro: FiltroEvaluaciones, orden: Orden, al: datetime
    ) -> Select[Any]:
        filtro.validar_comercios(self._config)
        orden.validar(CLAVES_EVALUACIONES)
        fuentes = _Fuentes(al)
        condiciones: list[ColumnElement[bool]] = [_E.c.evaluated_at <= al]
        if filtro.vista == "vigentes":
            vigentes = self._activas(al, [Resultado(r) for r in filtro.resultados] or None)
            condiciones.append(_E.c.id.in_(vigentes))
        else:
            condiciones.append(_E.c.listing_id.is_not(None))
            if filtro.resultados:
                condiciones.append(_E.c.result.in_(sorted(filtro.resultados)))
        if filtro.desde is not None:
            condiciones.append(_E.c.evaluated_at >= filtro.desde)
        if filtro.hasta is not None:
            condiciones.append(_E.c.evaluated_at <= filtro.hasta)
        if filtro.niveles:
            condiciones.append(_E.c.alert_level.in_(sorted(filtro.niveles)))
        if filtro.canales:
            condiciones.append(_E.c.chosen_channel.in_(sorted(filtro.canales)))
        if filtro.comercios:
            condiciones.append(_L.c.retailer_code.in_(sorted(filtro.comercios)))
        if filtro.categorias:
            condiciones.append(_P.c.category.in_(sorted(filtro.categorias)))
        if filtro.calidades:
            condiciones.append(_E.c.price_quality.in_(sorted(filtro.calidades)))
        if filtro.confianzas:
            condiciones.append(_E.c.confidence.in_(sorted(filtro.confianzas)))
        if filtro.motivos:
            condiciones.append(_E.c.reasons.overlap(sorted(filtro.motivos)))
        if filtro.ya_no_recomendada is not None:
            condiciones.append(_E.c.no_longer_recommended.is_(filtro.ya_no_recomendada))
        columnas = {
            "nivel": _rango_de_nivel(_E.c.alert_level),
            "rendimiento": fuentes.del_nivel.c.monthly_yield_pct,
            "ganancia": fuentes.del_nivel.c.total_profit,
            "margen_pct": fuentes.del_nivel.c.adjusted_margin_pct,
            "descuento": _E.c.real_discount,
            "observada": fuentes.oferta.c.observed_at,
            "evaluada": _E.c.evaluated_at,
        }
        consulta = select(*fuentes.columnas()).select_from(fuentes.union).where(*condiciones)
        return _ordenar(consulta, orden, columnas)

    def _fila_evaluacion(self, f: Fila, al: datetime) -> FilaEvaluacion:
        e = _con(f, "e_")
        elegido = e["chosen_channel"]
        canales = {
            c["channel"]: self._canal(c, c["channel"] == elegido)
            for c in (_con(f, "am_"), _con(f, "lo_"))
            if c["channel"] is not None
        }
        oferta = self._oferta(f)
        return FilaEvaluacion(
            id=e["id"],
            producto=_nombre({"brand": f["p_brand"], "model": f["p_model"]}, oferta),
            comercio=Codigo.de_comercio(f["l_retailer_code"]),
            sucursal=f["l_store_code"],
            precio=None if oferta is None else Monto.de(oferta["price"]),
            descuento_real=_porcentaje(e["real_discount"]),
            resultado=Codigo.de(e["result"]),
            nivel=_codigo(e["alert_level"]),
            canal_del_nivel=_codigo(e["alert_channel"]),
            canal_elegido=_codigo(elegido),
            amazon=canales.get(_AMAZON),
            local=canales.get(_LOCAL),
            calidad_precio=_codigo(e["price_quality"]),
            confianza=_codigo(e["confidence"]),
            motivo_principal=_codigo(e["main_reason"]),
            marcas=_codigos(e["marks"]),
            ya_no_recomendada=e["no_longer_recommended"],
            observada=None if oferta is None else self._momento(oferta["observed_at"], al),
            evaluada=self._momento(e["evaluated_at"], al),
            enlace_comercio=_enlace(f["l_canonical_url"]),
            antes=None if oferta is None else _monto(oferta["was_price"]),
            enlace_amazon=_enlace(f["x_amazon_url"]),
            gtin=f["x_gtin"],
            titulo=None if oferta is None else oferta["title"],
            categoria=_codigo(f["p_category"]),
            costo_compra=_monto(e["purchase_cost"]),
        )

    @staticmethod
    def _oferta(f: Fila) -> Fila | None:
        if f["o_observed_at"] is None:
            return None
        return {
            "observed_at": f["o_observed_at"],
            "price": f["o_price"],
            "title": f["o_title"],
            "was_price": f["o_was_price"],
        }

    def _canal(self, c: Fila, elegido: bool) -> CanalLeido:
        return CanalLeido(
            canal=Codigo.de(c["channel"]),
            estado=Codigo.de(c["state"]),
            causas=_codigos([*c["closed_causes"], *c["review_causes"]]),
            precio_venta=_monto(c["sale_price"]),
            costo_venta=_monto(c["selling_cost"]),
            margen_neto=_monto(c["net_margin"]),
            margen_ajustado=_monto(c["adjusted_margin"]),
            margen_neto_pct=_porcentaje(c["net_margin_pct"]),
            margen_ajustado_pct=_porcentaje(c["adjusted_margin_pct"]),
            rendimiento_mensual=_porcentaje(c["monthly_yield_pct"]),
            devoluciones=_monto(c["returns_cost"]),
            castigo=_monto(c["drop_penalty"]),
            ganancia_total=_monto(c["total_profit"]),
            unidades=c["units"],
            dias_para_recuperar=_entero(c["days_to_recover"]),
            nivel=_codigo(c["level"]),
            nivel_calculado=_codigo(c["calculated_level"]),
            marcas=_codigos(c["marks"]),
            elegido=elegido,
        )

    def _canal_o_none(self, c: Fila) -> CanalLeido | None:
        return None if c["channel"] is None else self._canal(c, False)

    # --- Revisión manual ------------------------------------------------------------------

    def revision_manual(
        self, filtro: FiltroRevision, orden: Orden, pagina: PedidoDePagina, al: datetime
    ) -> Pagina[FilaRevision]:
        al = _con_zona(al, "al")
        filtro.validar_comercios(self._config)
        orden.validar(CLAVES_REVISION)
        fuentes = _Fuentes(al)
        vigentes = self._activas(al, {Resultado.REVISION_MANUAL})
        # La cadena hacia atrás por ``previous_evaluation_id`` mientras siga en REVISION_MANUAL;
        # "desde" es la evaluada de su último eslabón.
        cadena = (
            select(
                _E.c.id.label("raiz"),
                _E.c.previous_evaluation_id.label("previa"),
                _E.c.evaluated_at.label("evaluada"),
                literal_column("0", Integer).label("n"),
            )
            .where(_E.c.id.in_(vigentes), _E.c.evaluated_at <= al)
            .cte("cadena", recursive=True)
        )
        anterior = _E.alias("anterior")
        cadena = cadena.union_all(
            select(
                cadena.c.raiz,
                anterior.c.previous_evaluation_id,
                anterior.c.evaluated_at,
                cadena.c.n + 1,
            ).where(
                anterior.c.id == cadena.c.previa,
                anterior.c.result == Resultado.REVISION_MANUAL.value,
                anterior.c.evaluated_at <= al,
            )
        )
        desde = (
            select(cadena.c.raiz, cadena.c.evaluada)
            .ext(distinct_on(cadena.c.raiz))
            .order_by(cadena.c.raiz, cadena.c.n.desc())
            .subquery("desde")
        )
        condiciones: list[ColumnElement[bool]] = [_E.c.evaluated_at <= al]
        if filtro.motivos:
            condiciones.append(_E.c.reasons.overlap(sorted(filtro.motivos)))
        if filtro.comercios:
            condiciones.append(_L.c.retailer_code.in_(sorted(filtro.comercios)))
        if filtro.categorias:
            condiciones.append(_P.c.category.in_(sorted(filtro.categorias)))
        if filtro.canales_por_revisar:
            condiciones.append(
                select(literal(1))
                .where(
                    _K.c.evaluation_id == _E.c.id,
                    _K.c.state == EstadoCanal.POR_REVISAR.value,
                    _K.c.channel.in_(sorted(filtro.canales_por_revisar)),
                )
                .exists()
            )
        nivel_calculado = (
            select(func.min(_rango_de_nivel(_K.c.calculated_level)))
            .where(_K.c.evaluation_id == _E.c.id)
            .scalar_subquery()
        )
        columnas = {
            "nivel_calculado": nivel_calculado,
            "desde": desde.c.evaluada,
            "evaluada": _E.c.evaluated_at,
        }
        consulta = (
            select(*fuentes.columnas(), desde.c.evaluada.label("desde"))
            .select_from(fuentes.union.join(desde, desde.c.raiz == _E.c.id))
            .where(*condiciones)
        )
        consulta = _ordenar(consulta, orden, columnas)
        inicio = self._inicio(pagina, al)
        filas = self._correr(
            lambda c: c.execute(consulta.offset(inicio).limit(pagina.limite + 1)).mappings().all()
        )
        return self._pagina([self._fila_revision(f, al) for f in filas], pagina, al, inicio)

    def _fila_revision(self, f: Fila, al: datetime) -> FilaRevision:
        e = _con(f, "e_")
        amazon, local = _con(f, "am_"), _con(f, "lo_")
        presentes = [c for c in (amazon, local) if c["channel"] is not None]
        niveles = [
            _RANGO_NIVEL[c["calculated_level"]]
            for c in presentes
            if c["calculated_level"] is not None
        ]
        calculado = min(niveles, default=None)
        principal = e["main_reason"]
        oferta = self._oferta(f)
        return FilaRevision(
            id=e["id"],
            producto=_nombre({"brand": f["p_brand"], "model": f["p_model"]}, oferta),
            comercio=Codigo.de_comercio(f["l_retailer_code"]),
            sucursal=f["l_store_code"],
            precio=None if oferta is None else Monto.de(oferta["price"]),
            motivo_principal=_codigo(principal),
            motivos=_codigos(e["reasons"]),
            marcas=_codigos(e["marks"]),
            nivel_calculado=None if calculado is None else Codigo.de(list(Nivel)[calculado]),
            canales_por_revisar=_codigos(
                c["channel"] for c in presentes if c["state"] == EstadoCanal.POR_REVISAR.value
            ),
            amazon=self._canal_o_none(amazon),
            local=self._canal_o_none(local),
            que_la_resolveria=None
            if principal is None
            else textos.que_la_resolveria(Motivo(principal)),
            desde=self._momento(f["desde"], al),
            evaluada=self._momento(e["evaluated_at"], al),
            enlace_comercio=_enlace(f["l_canonical_url"]),
            titulo=None if oferta is None else oferta["title"],
            categoria=_codigo(f["p_category"]),
        )

    # --- Detalle --------------------------------------------------------------------------

    def evaluacion(self, id: UUID, *, al: datetime | None = None) -> DetalleEvaluacion | None:
        id = _uuid(id, "id")
        limite = None if al is None else _con_zona(al, "al")

        def tx(c: Connection) -> tuple[Any, ...] | None:
            fila = _una(c, _E, _E.c.id == id)
            if fila is None or (limite is not None and fila["evaluated_at"] > limite):
                return None
            referencia = limite or fila["evaluated_at"]
            canales = _leer(c, _K, _K.c.evaluation_id == id)
            registro = evaluacion_de_filas(fila, canales)
            version = self._version(c, fila["config_version_id"], referencia)
            if isinstance(registro, RegistroRechazo):
                return (
                    referencia,
                    fila,
                    canales,
                    registro,
                    version,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                )
            oferta = (
                None
                if fila["offer_observation_id"] is None
                else c.execute(
                    select(_O.c.observed_at, _O.c.price, _O.c.title, _O.c.was_price)
                    .where(
                        _O.c.observation_id == fila["offer_observation_id"],
                        _O.c.observed_at <= referencia,
                    )
                    .order_by(_O.c.observed_at)
                    .limit(1)
                )
                .mappings()
                .first()
            )
            publicacion = (
                None
                if registro.id_publicacion is None
                else _una(c, _L, _L.c.id == registro.id_publicacion)
            )
            producto = (
                None
                if registro.id_producto is None
                else _una(c, _P, _P.c.id == registro.id_producto)
            )
            siguiente = select(_E.c.id).where(_E.c.previous_evaluation_id == id)
            if limite is not None:
                siguiente = siguiente.where(_E.c.evaluated_at <= limite)
            id_siguiente = c.execute(siguiente.order_by(_E.c.id).limit(1)).scalar_one_or_none()
            # DEC-356: la publicación de la ficha de Amazon más reciente del producto.
            amazon_url = (
                None
                if registro.id_producto is None
                else c.execute(
                    select(_L.c.canonical_url)
                    .select_from(_A.join(_L, _L.c.id == _A.c.listing_id))
                    .where(_A.c.product_id == registro.id_producto, _A.c.observed_at <= referencia)
                    .order_by(_A.c.observed_at.desc())
                    .limit(1)
                ).scalar_one_or_none()
            )
            gtin = (
                None
                if registro.id_producto is None
                else c.execute(select(_gtin(registro.id_producto))).scalar_one_or_none()
            )
            return (
                referencia,
                fila,
                canales,
                registro,
                version,
                oferta,
                publicacion,
                producto,
                id_siguiente,
                amazon_url,
                gtin,
            )

        leido = self._correr(tx)
        if leido is None:
            return None
        (
            referencia,
            fila,
            canales,
            registro,
            version,
            oferta,
            publicacion,
            producto,
            siguiente,
            amazon_url,
            gtin,
        ) = leido
        if isinstance(registro, RegistroRechazo):
            return self._detalle_rechazo(registro, referencia, version)
        if not isinstance(registro, RegistroEvaluacion):
            return None
        detalle = self._detalle(
            registro, fila, canales, version, oferta, publicacion, producto, siguiente, referencia
        )
        return replace(
            detalle,
            antes=None if oferta is None else _monto(oferta["was_price"]),
            enlace_amazon=_enlace(amazon_url),
            gtin=gtin,
            titulo=None if oferta is None else oferta["title"],
            categoria=None if producto is None else _codigo(producto["category"]),
            id_producto=registro.id_producto,
        )

    def _detalle_rechazo(
        self, r: RegistroRechazo, referencia: datetime, version: VersionConfiguracionLeida | None
    ) -> DetalleEvaluacion:
        return DetalleEvaluacion(
            id=r.id,
            resultado=Codigo.de(Resultado.RECHAZADA_VALIDACION),
            evaluada=self._momento(r.evaluado_en, referencia),
            producto=None,
            comercio=None,
            sucursal=None,
            precio=None,
            observada=None,
            enlace_comercio=None,
            nivel=None,
            canal_del_nivel=None,
            canal_elegido=None,
            calidad_precio=None,
            confianza=None,
            identificacion=None,
            en_una_frase=None,
            motivo_principal=None,
            motivos=(),
            marcas=(),
            motivo_rechazo=Codigo.de(r.motivo_rechazo),
            que_significa=textos.que_significa(r.motivo_rechazo),
            descuento_anunciado=None,
            descuento_real=None,
            costo_compra=None,
            referencias=None,
            canales=(),
            observaciones_usadas=(),
            configuracion=version,
            versiones_rn=tuple(sorted(r.versiones_rn.items())),
            id_anterior=None,
            id_siguiente=None,
            referencias_cambiadas=(),
            ya_no_recomendada=False,
            id_carga=r.id_carga,
            renglon=r.renglon,
        )

    def _detalle(
        self,
        r: RegistroEvaluacion,
        e: Fila,
        filas_canales: list[Fila],
        version: VersionConfiguracionLeida | None,
        oferta: Fila | None,
        publicacion: Fila | None,
        producto: Fila | None,
        id_siguiente: UUID | None,
        referencia: datetime,
    ) -> DetalleEvaluacion:
        orden_canales = list(Canal)
        canales = tuple(
            self._canal(c, c["channel"] == e["chosen_channel"])
            for c in sorted(filas_canales, key=lambda c: orden_canales.index(Canal(c["channel"])))
        )
        refs = r.referencias
        return DetalleEvaluacion(
            id=r.id,
            resultado=Codigo.de(r.resultado),
            evaluada=self._momento(r.evaluado_en, referencia),
            producto=None if producto is None else _nombre(producto, oferta),
            comercio=None
            if publicacion is None
            else Codigo.de_comercio(publicacion["retailer_code"]),
            sucursal=None if publicacion is None else publicacion["store_code"],
            precio=None if oferta is None else Monto.de(oferta["price"]),
            observada=None if oferta is None else self._momento(oferta["observed_at"], referencia),
            enlace_comercio=None if publicacion is None else _enlace(publicacion["canonical_url"]),
            nivel=_codigo(e["alert_level"]),
            canal_del_nivel=_codigo(e["alert_channel"]),
            canal_elegido=_codigo(e["chosen_channel"]),
            calidad_precio=_codigo(e["price_quality"]),
            confianza=_codigo(e["confidence"]),
            identificacion=_codigo(e["identification"]),
            en_una_frase=self._en_una_frase(r, filas_canales, oferta),
            motivo_principal=_codigo(e["main_reason"]),
            motivos=_codigos(e["reasons"]),
            marcas=_codigos(e["marks"]),
            motivo_rechazo=None,
            que_significa=None,
            descuento_anunciado=_porcentaje(r.descuento_anunciado),
            descuento_real=_porcentaje(r.descuento_real),
            costo_compra=_monto(r.costo_compra),
            referencias=_referencias(refs),
            canales=canales,
            observaciones_usadas=tuple(
                ObservacionUsadaLeida(o.id, self._momento(o.fecha, referencia))
                for o in r.observaciones_usadas
            ),
            configuracion=version,
            versiones_rn=tuple(sorted(r.versiones_rn.items())),
            id_anterior=r.id_evaluacion_anterior,
            id_siguiente=id_siguiente,
            referencias_cambiadas=_codigos(c.value for c in r.referencias_cambiadas),
            ya_no_recomendada=r.ya_no_recomendado,
            id_carga=r.id_carga,
            renglon=None,
            datos_de=None
            if r.entrada.recalculado_en is None
            else self._momento(r.entrada.instante, referencia),
        )

    @staticmethod
    def _en_una_frase(
        r: RegistroEvaluacion, filas_canales: list[Fila], oferta: Fila | None
    ) -> str | None:
        """ "En una frase" con cifras guardadas; sin alguna de ellas, ``None``."""
        elegido = (
            None
            if r.canal_elegido is None
            else next((c for c in filas_canales if c["channel"] == r.canal_elegido.value), None)
        )
        refs = r.referencias
        if (
            oferta is None
            or refs is None
            or refs.precio_habitual is None
            or r.descuento_real is None
            or elegido is None
            or elegido["sale_price"] is None
            or elegido["adjusted_margin"] is None
        ):
            return None
        return textos.en_una_frase(
            habitual=Monto.de(refs.precio_habitual).texto,
            hoy=Monto.de(oferta["price"]).texto,
            descuento=Porcentaje.de(r.descuento_real).texto,
            canal=Codigo.de(r.canal_elegido).texto,
            venta=Monto.de(elegido["sale_price"]).texto,
            ganancia=Monto.de(abs(elegido["adjusted_margin"])).texto,
            pierde=elegido["adjusted_margin"] < 0,
        )

    def entrada(self, id: UUID) -> Mapping[str, Any] | None:
        id = _uuid(id, "id")
        consulta = select(cast(_E.c.input_snapshot, Text)).where(_E.c.id == id)
        fila = self._correr(lambda c: c.execute(consulta).first())
        if fila is None or fila[0] is None:
            return None
        return _json(fila[0])

    # --- Cargas ---------------------------------------------------------------------------

    def cargas(
        self, filtro: FiltroCargas, pagina: PedidoDePagina, al: datetime
    ) -> Pagina[FilaCarga]:
        al = _con_zona(al, "al")
        condiciones: list[ColumnElement[bool]] = [_C.c.started_at <= al]
        if filtro.desde is not None:
            condiciones.append(_C.c.started_at >= filtro.desde)
        if filtro.hasta is not None:
            condiciones.append(_C.c.started_at <= filtro.hasta)
        if filtro.con_rechazos is not None:
            condiciones.append(_C.c.rejected > 0 if filtro.con_rechazos else _C.c.rejected == 0)
        if filtro.formatos:
            condiciones.append(_C.c.format.in_(sorted(filtro.formatos)))
        inicio = self._inicio(pagina, al)
        consulta = (
            select(*_planas(_C), _V.c.version.label("config_version"))
            .select_from(_C.outerjoin(_V, _V.c.id == _C.c.config_version_id))
            .where(*condiciones)
            .order_by(_C.c.started_at.desc(), _C.c.id.desc())
            .offset(inicio)
            .limit(pagina.limite + 1)
        )
        filas = self._correr(lambda c: c.execute(consulta).mappings().all())
        return self._pagina(
            [self._fila_carga(f, f["config_version"], al) for f in filas], pagina, al, inicio
        )

    def carga(self, id: UUID, *, al: datetime | None = None) -> DetalleCarga | None:
        id = _uuid(id, "id")
        limite = None if al is None else _con_zona(al, "al")

        def tx(c: Connection) -> tuple[Any, ...] | None:
            fila = _una(c, _C, _C.c.id == id)
            if fila is None or (limite is not None and fila["started_at"] > limite):
                return None
            rechazos = _leer(c, _R, _R.c.load_run_id == id, orden=(_R.c.line_number,))
            condiciones = [_E.c.load_run_id == id]
            if limite is not None:
                condiciones.append(_E.c.evaluated_at <= limite)
            evaluaciones = [
                dict(r)
                for r in c.execute(
                    select(
                        _E.c.id,
                        _E.c.result,
                        _E.c.alert_level,
                        _E.c.main_reason,
                        _E.c.line_number,
                        _E.c.evaluated_at,
                        _E.c.product_id,
                        _P.c.brand,
                        _P.c.model,
                    )
                    .select_from(_E.outerjoin(_P, _P.c.id == _E.c.product_id))
                    .where(*condiciones)
                    .order_by(_E.c.evaluated_at, _E.c.id)
                ).mappings()
            ]
            version = c.execute(
                select(_V.c.version).where(_V.c.id == fila["config_version_id"])
            ).scalar_one_or_none()
            return fila, rechazos, evaluaciones, version

        leido = self._correr(tx)
        if leido is None:
            return None
        fila, rechazos, evaluaciones, version = leido
        referencia = limite or fila["finished_at"] or fila["started_at"]
        if limite is None:
            referencia = max([referencia, *(e["evaluated_at"] for e in evaluaciones)])
        por_motivo = _json(fila["rejected_by_reason"])
        return DetalleCarga(
            carga=self._fila_carga(fila, version, referencia),
            rechazados_por_motivo=tuple(
                (Codigo.de(motivo), cantidad) for motivo, cantidad in sorted(por_motivo.items())
            ),
            rechazos=tuple(
                FilaRechazo(
                    renglon=r["line_number"],
                    tipo=_codigo(r["record_type"]),
                    motivo=Codigo.de(r["reason"]),
                    campo=r["field"],
                    que_significa=textos.que_significa(r["reason"]),
                )
                for r in rechazos
            ),
            evaluaciones=tuple(
                EvaluacionDeCarga(
                    id=e["id"],
                    resultado=Codigo.de(e["result"]),
                    renglon=e["line_number"],
                    evaluada=self._momento(e["evaluated_at"], referencia),
                    producto=None if e["product_id"] is None else _nombre(e, None),
                    nivel=_codigo(e["alert_level"]),
                    motivo_principal=_codigo(e["main_reason"]),
                )
                for e in evaluaciones
            ),
        )

    def _fila_carga(self, c: Fila, version: str | None, al: datetime) -> FilaCarga:
        # Una carga que a ``al`` todavía no terminaba se ve sin fin.
        fin = c["finished_at"] if c["finished_at"] is not None and c["finished_at"] <= al else None
        return FilaCarga(
            id=c["id"],
            archivo=c["file_name"],
            huella=c["file_sha256"],
            formato=Codigo.de(c["format"]),
            tipo_registro=_codigo(c["record_type"]),
            inicio=self._momento(c["started_at"], al),
            fin=None if fin is None else self._momento(fin, al),
            duracion_segundos=None if fin is None else int((fin - c["started_at"]).total_seconds()),
            cargados=c["loaded"],
            rechazados=c["rejected"],
            duplicados=c["duplicates"],
            id_version_configuracion=c["config_version_id"],
            version_configuracion=version,
        )

    # --- Configuración --------------------------------------------------------------------

    def configuracion(
        self, id: int, *, al: datetime | None = None
    ) -> VersionConfiguracionLeida | None:
        if not isinstance(id, int) or isinstance(id, bool):
            raise TypeError("id: se esperaba un entero")
        limite = None if al is None else _con_zona(al, "al")
        fila = self._correr(
            lambda c: (
                c.execute(
                    select(_V.c.id, _V.c.version, _V.c.sha256, _V.c.loaded_at).where(_V.c.id == id)
                )
                .mappings()
                .first()
            )
        )
        if fila is None or (limite is not None and fila["loaded_at"] > limite):
            return None
        return self._leida(fila, limite or fila["loaded_at"])

    def _version(
        self, c: Connection, id_: int | None, referencia: datetime
    ) -> VersionConfiguracionLeida | None:
        if id_ is None:
            return None
        fila = (
            c.execute(
                select(_V.c.id, _V.c.version, _V.c.sha256, _V.c.loaded_at).where(_V.c.id == id_)
            )
            .mappings()
            .first()
        )
        return None if fila is None else self._leida(fila, referencia)

    def _leida(self, fila: Fila, referencia: datetime) -> VersionConfiguracionLeida:
        return VersionConfiguracionLeida(
            id=fila["id"],
            version=fila["version"],
            huella=fila["sha256"],
            cargada=self._momento(fila["loaded_at"], referencia),
        )

    # --- Artículos (T47) ------------------------------------------------------------------

    def articulos(
        self, filtro: FiltroArticulos, orden: Orden, pagina: PedidoDePagina, al: datetime
    ) -> Pagina[FilaArticulo]:
        al = _con_zona(al, "al")
        filtro.validar_comercios(self._config)
        orden.validar(CLAVES_ARTICULOS)
        inicio = self._inicio(pagina, al)

        def tx(c: Connection) -> list[FilaArticulo]:
            motor = self._motor_articulos(c, al, evaluaciones="ultimas", con_vigentes=True)
            ids = motor.ids(filtro, orden)
            return [motor.fila(i) for i in ids[inicio : inicio + pagina.limite + 1]]

        return self._pagina(self._correr(tx), pagina, al, inicio)

    def articulos_todos(
        self, filtro: FiltroArticulos, orden: Orden, al: datetime, maximo: int
    ) -> tuple[FilaArticulo, ...]:
        al = _con_zona(al, "al")
        if not isinstance(maximo, int) or isinstance(maximo, bool) or maximo < 1:
            raise ValueError("maximo: se esperaba un entero positivo")
        filtro.validar_comercios(self._config)
        orden.validar(CLAVES_ARTICULOS)

        def tx(c: Connection) -> tuple[FilaArticulo, ...]:
            motor = self._motor_articulos(c, al, evaluaciones="ultimas", con_vigentes=True)
            ids = motor.ids(filtro, orden)
            if len(ids) > maximo:
                raise DemasiadasFilas
            return tuple(motor.fila(i) for i in ids)

        return self._correr(tx)

    def articulo(self, id: UUID, al: datetime) -> DetalleArticulo | None:
        id = _uuid(id, "id")
        al = _con_zona(al, "al")

        def tx(c: Connection) -> DetalleArticulo | None:
            motor = self._motor_articulos(c, al, id, evaluaciones="todas")
            if not motor.visible(id):
                return None
            referencias: dict[UUID, ReferenciasLeidas | None] = {}
            for id_evaluacion in motor.ultimas_evaluaciones(id):
                fila = _una(c, _E, _E.c.id == id_evaluacion)
                registro = (
                    None
                    if fila is None
                    else evaluacion_de_filas(
                        fila, _leer(c, _K, _K.c.evaluation_id == id_evaluacion)
                    )
                )
                referencias[id_evaluacion] = (
                    _referencias(registro.referencias)
                    if isinstance(registro, RegistroEvaluacion)
                    else None
                )
            return motor.detalle(id, referencias)

        return self._correr(tx)

    def precios(
        self,
        id: UUID,
        desde: datetime | None,
        hasta: datetime | None,
        comercio: str | None,
        al: datetime,
    ) -> tuple[SeriePrecios, ...] | None:
        id = _uuid(id, "id")
        al = _con_zona(al, "al")
        validar_serie(desde, hasta, comercio, self._config)

        def tx(c: Connection) -> tuple[SeriePrecios, ...] | None:
            motor = self._motor_articulos(c, al, id)
            if not motor.visible(id):
                return None
            consulta = select(*_planas(_O)).where(
                _O.c.listing_id.in_(motor.publicaciones(id)), *_rango_de_serie(_O, desde, hasta, al)
            )
            return motor.series_precios(id, _filas(c, consulta), comercio)

        return self._correr(tx)

    def disponibilidad(
        self,
        id: UUID,
        desde: datetime | None,
        hasta: datetime | None,
        comercio: str | None,
        al: datetime,
    ) -> tuple[SerieDisponibilidad, ...] | None:
        id = _uuid(id, "id")
        al = _con_zona(al, "al")
        validar_serie(desde, hasta, comercio, self._config)

        def tx(c: Connection) -> tuple[SerieDisponibilidad, ...] | None:
            motor = self._motor_articulos(c, al, id)
            if not motor.visible(id):
                return None
            consulta = select(*_planas(_D)).where(
                _D.c.listing_id.in_(motor.publicaciones(id)), *_rango_de_serie(_D, desde, hasta, al)
            )
            return motor.series_disponibilidad(id, _filas(c, consulta), comercio)

        return self._correr(tx)

    def amazon(
        self, id: UUID, desde: datetime | None, hasta: datetime | None, al: datetime
    ) -> tuple[PuntoAmazon, ...] | None:
        id = _uuid(id, "id")
        al = _con_zona(al, "al")
        validar_serie(desde, hasta, None, self._config)

        def tx(c: Connection) -> tuple[PuntoAmazon, ...] | None:
            motor = self._motor_articulos(c, al, id)
            if not motor.visible(id):
                return None
            consulta = select(*_planas(_A)).where(
                _A.c.product_id == id, *_rango_de_serie(_A, desde, hasta, al)
            )
            return motor.puntos_amazon(_filas(c, consulta))

        return self._correr(tx)

    def capturas(self, id: UUID, al: datetime) -> CapturasArticulo | None:
        id = _uuid(id, "id")
        al = _con_zona(al, "al")

        def tx(c: Connection) -> CapturasArticulo | None:
            motor = self._motor_articulos(c, al, id)
            if not motor.visible(id):
                return None

            def del_producto(tabla: Any, *columnas: str) -> list[Fila]:
                consulta = select(*(tabla.c[n] for n in ("id", "captured_at", "date", *columnas)))
                return _filas(
                    c, consulta.where(tabla.c.product_id == id, tabla.c.captured_at <= al)
                )

            categoria = motor.categoria(id)
            demanda = (
                []
                if categoria is None
                else _filas(
                    c,
                    select(*(_N.c[n] for n in ("id", "captured_at", "date", "category", "level")))
                    .where(_N.c.category == categoria, _N.c.captured_at <= al)
                    .order_by(_N.c.date.desc(), _N.c.captured_at.desc(), _N.c.id.desc())
                    .limit(1),
                )
            )
            columnas = ("id", "recorded_at", "removed_at", "recalculated_at")
            return motor.capturas(
                del_producto(
                    _CP,
                    "condition",
                    "asking_price",
                    "currency",
                    "exchange_rate",
                    "price_usd",
                    "city",
                    "sold",
                ),
                del_producto(_ES, "condition", "price"),
                del_producto(_MS, "value", "source"),
                demanda,
                _filas(
                    c,
                    select(*(_LP.c[n] for n in columnas)).where(
                        _LP.c.product_id == id, _LP.c.recorded_at <= al
                    ),
                ),
                ultimo_tipo_de_cambio(
                    _filas(
                        c,
                        select(_LP.c.id, _LP.c.recorded_at, _LP.c.exchange_rate)
                        .where(_LP.c.exchange_rate.is_not(None), _LP.c.recorded_at <= al)
                        .order_by(_LP.c.recorded_at.desc(), _LP.c.id.desc())
                        .limit(1),
                    )
                ),
            )

        return self._correr(tx)

    def _motor_articulos(
        self,
        c: Connection,
        al: datetime,
        id_producto: UUID | None = None,
        *,
        evaluaciones: Literal["ninguna", "ultimas", "todas"] = "ninguna",
        con_vigentes: bool = False,
    ) -> _MotorArticulos:
        """Las filas que ve ``_MotorArticulos`` a ``al``: las de todos los productos
        (``id_producto`` ``None``) o las de uno. De las evaluaciones, ``"ultimas"`` trae solo la
        última de cada producto y ``"todas"``, todas las del producto; sin los rechazos."""
        de_publicaciones = select(*_planas(_L))
        de_productos = select(*_planas(_P))
        de_identificadores = select(_I.c.kind, _I.c.value, _I.c.product_id)
        if id_producto is not None:
            de_publicaciones = de_publicaciones.where(_L.c.product_id == id_producto)
            de_productos = de_productos.where(_P.c.id == id_producto)
            de_identificadores = de_identificadores.where(_I.c.product_id == id_producto)
        publicaciones = _filas(c, de_publicaciones)

        def ultimas(tabla: Any) -> dict[UUID, Fila]:
            """La fila de mayor ``observed_at`` (y ``observation_id``) de cada publicación."""
            consulta = select(*_planas(tabla)).where(tabla.c.observed_at <= al)
            if id_producto is not None:
                consulta = consulta.where(tabla.c.listing_id.in_([p["id"] for p in publicaciones]))
            consulta = consulta.ext(distinct_on(tabla.c.listing_id)).order_by(
                tabla.c.listing_id, tabla.c.observed_at.desc(), tabla.c.observation_id.desc()
            )
            return {f["listing_id"]: f for f in _filas(c, consulta)}

        propias = select(*_planas(_E)).where(
            _E.c.product_id.is_not(None),
            _E.c.evaluated_at <= al,
            _E.c.result != _RECHAZADA,
        )
        if id_producto is not None:
            propias = propias.where(_E.c.product_id == id_producto)
        if evaluaciones == "ultimas":
            propias = propias.ext(distinct_on(_E.c.product_id)).order_by(
                _E.c.product_id, _E.c.evaluated_at.desc(), _E.c.id.desc()
            )
        vigentes = (
            _filas(c, select(*_planas(_E)).where(_E.c.id.in_(consulta_vigentes(al))))
            if con_vigentes
            else []
        )
        return _MotorArticulos(
            de_clientes=self._de_clientes(c, al) if con_vigentes else (),
            al=al,
            momento=self._momento,
            productos={p["id"]: p for p in _filas(c, de_productos)},
            identificadores=_filas(c, de_identificadores),
            publicaciones={p["id"]: p for p in publicaciones},
            ultimas=ultimas(_O),
            disponibilidades=ultimas(_D),
            evaluaciones=[] if evaluaciones == "ninguna" else _filas(c, propias),
            vigentes=vigentes,
        )

    def _de_clientes(self, c: Connection, al: datetime) -> set[UUID]:
        """Como en memoria: los productos con un precio que entregó un ``REQUEST`` y ninguna
        publicación descubierta en una página de ofertas."""
        from oip.adquisicion.tipos import TipoTrabajo

        cj, wr, di = tablas_a.crawl_job, tablas_a.worker_receipt, tablas_a.discovered_item
        pedidas = (
            select(wr.c.load_run_id)
            .join(cj, cj.c.id == wr.c.crawl_job_id)
            .where(cj.c.kind == TipoTrabajo.REQUEST.value, wr.c.load_run_id.is_not(None))
        )
        descubiertas = select(di.c.listing_id).where(
            di.c.listing_id.is_not(None), di.c.first_seen_at <= al
        )
        consulta = (
            select(_O.c.product_id)
            .where(_O.c.observed_at <= al, _O.c.load_run_id.in_(pedidas))
            .except_(
                select(_O.c.product_id).where(
                    _O.c.observed_at <= al, _O.c.listing_id.in_(descubiertas)
                )
            )
        )
        return set(c.execute(consulta).scalars())

    # --- Registros de Jesús (T53) -------------------------------------------------------

    def resultados_reales(self, al: datetime) -> tuple[ResultadoRealLeido, ...]:
        al = _con_zona(al, "al")

        def tx(c: Connection) -> tuple[ResultadoRealLeido, ...]:
            filas = _filas(c, select(*_RR.c).where(_RR.c.captured_at <= al))
            ids = {f["evaluation_id"] for f in filas}
            elegidos = (
                c.execute(
                    select(_E.c.id, _E.c.chosen_channel).where(
                        _E.c.id.in_(ids), _E.c.evaluated_at <= al
                    )
                ).all()
                if ids
                else []
            )
            canal_elegido = {id_: canal for id_, canal in elegidos}
            return armar_resultados_reales(filas, canal_elegido, lambda m: self._momento(m, al))

        return self._correr(tx)

    def oferta(self, id_: UUID, al: datetime) -> FilaEvaluacion | None:
        al = _con_zona(al, "al")
        return self._correr(lambda c: self._filas_por_id(c, {id_}, al).get(id_))

    def compras(self, al: datetime) -> Compras:
        al = _con_zona(al, "al")

        def tx(c: Connection) -> Compras:
            def vigentes(tabla: Any) -> list[Fila]:
                quitada = tabla.c.removed_at
                return _filas(
                    c,
                    select(*tabla.c).where(
                        tabla.c.recorded_at <= al, or_(quitada.is_(None), quitada > al)
                    ),
                )

            compras = vigentes(tablas_compras.purchase)
            ofertas = self._filas_por_id(c, {f["evaluation_id"] for f in compras}, al)
            return armar_compras(
                compras,
                vigentes(tablas_compras.purchase_sale),
                ofertas,
                lambda m: self._momento(m, al),
            )

        return self._correr(tx)

    def tiendas(self, al: datetime) -> tuple[TiendaLeida, ...]:
        al = _con_zona(al, "al")

        def tx(c: Connection) -> list[Fila]:
            columnas = ("id", "store_code", "product_id", "evaluation_id", "result", "visited_at")
            consulta = select(*(_SV.c[n] for n in columnas)).where(
                _SV.c.captured_at <= al, _SV.c.visited_at <= al
            )
            return _filas(c, consulta)

        filas = self._correr(tx)
        return armar_tiendas(filas, self._config, lambda m: self._momento(m, al))

    # --- Viajes y avisos (T60) ------------------------------------------------------------

    @staticmethod
    def _estados_vigentes(
        c: Connection, al: datetime, ids: set[UUID] | None = None
    ) -> dict[UUID, Fila]:
        """Los estados de viaje vigentes a ``al`` (de ``ids``, si se dan)."""
        vigentes = consulta_vigentes(al, resultados={Resultado.NIVEL_ASIGNADO})
        condiciones = [_TS.c.evaluation_id.in_(vigentes), _TS.c.updated_at <= al]
        if ids is not None:
            condiciones.append(_TS.c.evaluation_id.in_(ids))
        filas = _filas(c, select(*_TS.c).where(*condiciones))
        return _avisos.estados_vigentes(filas, (f["evaluation_id"] for f in filas), al)

    @staticmethod
    def _avisos_por_id(c: Connection, ids: set[UUID]) -> dict[UUID, Fila]:
        if not ids:
            return {}
        return {f["id"]: f for f in _filas(c, select(*_AV.c).where(_AV.c.id.in_(ids)))}

    def _con_viaje_y_aviso(
        self, c: Connection, filas: list[FilaEvaluacion], al: datetime
    ) -> list[FilaEvaluacion]:
        ids = {f.id for f in filas}
        if not ids:
            return filas
        decisiones = {
            f["evaluation_id"]: f
            for f in _filas(c, select(*_AD.c).where(_AD.c.evaluation_id.in_(ids)))
        }
        avisos = self._avisos_por_id(
            c, {d["alert_id"] for d in decisiones.values() if d["alert_id"] is not None}
        )
        return _avisos.con_viaje_y_aviso(
            filas,
            self._estados_vigentes(c, al, ids),
            decisiones,
            avisos,
            al,
            lambda m: self._momento(m, al),
        )

    def _filas_por_id(
        self, c: Connection, ids: set[UUID], al: datetime
    ) -> dict[UUID, FilaEvaluacion]:
        if not ids:
            return {}
        fuentes = _Fuentes(al)
        consulta = (
            select(*fuentes.columnas())
            .select_from(fuentes.union)
            .where(_E.c.id.in_(ids), _E.c.evaluated_at <= al)
        )
        return {
            f["e_id"]: self._fila_evaluacion(f, al) for f in c.execute(consulta).mappings().all()
        }

    def viajes(self, al: datetime) -> Viajes:
        al = _con_zona(al, "al")

        def tx(c: Connection) -> Viajes:
            estados = self._estados_vigentes(c, al)
            ids_viaje = {e["trip_id"] for e in estados.values() if e["trip_id"] is not None}
            viajes = (
                {
                    f["id"]: f
                    for f in _filas(
                        c,
                        select(*_TR.c).where(_TR.c.id.in_(ids_viaje), _TR.c.computed_at <= al),
                    )
                }
                if ids_viaje
                else {}
            )
            filas = self._filas_por_id(c, _avisos.ids_de_viajes(estados), al)
            return _avisos.armar_viajes(estados, viajes, filas, al, lambda m: self._momento(m, al))

        return self._correr(tx)

    def avisos_no_entregados(self, al: datetime) -> tuple[AvisoNoEntregado, ...]:
        al = _con_zona(al, "al")

        def tx(c: Connection) -> tuple[AvisoNoEntregado, ...]:
            avisos = _filas(c, select(*_AV.c).where(_AV.c.undelivered_at <= al))
            ids = {a["id"] for a in avisos}
            decisiones = _filas(c, select(*_AD.c).where(_AD.c.alert_id.in_(ids))) if ids else []
            filas = self._filas_por_id(c, {d["evaluation_id"] for d in decisiones}, al)
            return _avisos.armar_no_entregados(
                avisos, decisiones, filas, lambda m: self._momento(m, al)
            )

        return self._correr(tx)

    def avisos_de_tienda(self, al: datetime) -> tuple[AvisoDeTiendaLeido, ...]:
        al = _con_zona(al, "al")

        def tx(c: Connection) -> tuple[list[Fila], dict[UUID, Fila]]:
            abiertos = _filas(
                c,
                select(*_SN.c).where(
                    _SN.c.raised_at <= al,
                    (_SN.c.cleared_at.is_(None)) | (_SN.c.cleared_at > al),
                ),
            )
            ids = {n["alert_id"] for n in abiertos if n["alert_id"] is not None}
            return abiertos, self._avisos_por_id(c, ids)

        abiertos, avisos = self._correr(tx)
        return _avisos.armar_avisos_de_tienda(
            abiertos, avisos, self._config, al, lambda m: self._momento(m, al)
        )

    # --- Descubiertos (T77) ----------------------------------------------------------------

    def descubiertos(self, al: datetime, *, todos: bool = False) -> tuple[DescubiertoLeido, ...]:
        al = _con_zona(al, "al")
        from oip.adquisicion.tipos import EstadoTrabajo, TipoTrabajo
        from oip.persistencia.lectura import _descubiertos

        di, cj = tablas_a.discovered_item, tablas_a.crawl_job

        def tx(c: Connection) -> tuple[list[Fila], list[tuple[str, str, str | None]]]:
            # El mínimo de cada comercio y su tope los aplica ``armar``.
            vistos = select(*di.c).where(di.c.first_seen_at <= al)
            if not todos:
                vistos = vistos.where(di.c.price_was > di.c.price_current)
            filas = _filas(c, vistos)
            abiertos = [
                (r.retailer, r.target, r.store_code)
                for r in c.execute(
                    select(cj.c.retailer, cj.c.target, cj.c.store_code).where(
                        cj.c.kind == TipoTrabajo.TRACK.value,
                        cj.c.state.in_(
                            (
                                EstadoTrabajo.PENDIENTE.value,
                                EstadoTrabajo.TOMADO.value,
                                EstadoTrabajo.REINTENTO.value,
                            )
                        ),
                        cj.c.created_at <= al,
                    )
                )
            ]
            return filas, abiertos

        filas, abiertos = self._correr(tx)
        cfg = self._config.contenido
        dp = tablas_a.discovery_page
        paginas = self._correr(
            lambda c: _filas(
                c,
                select(dp.c.retailer, dp.c.category, dp.c.nao, dp.c.state, dp.c.seen_at).where(
                    dp.c.seen_at >= al - timedelta(days=VENTANA_DIAS), dp.c.seen_at <= al
                ),
            )
        )
        lecturas, dias = vueltas(paginas, al), dias_de_vigencia(cfg)
        zona = ZoneInfo(cfg.general.timezone)
        return _descubiertos.armar(
            filas,
            abiertos,
            lambda m: self._momento(m, al),
            cfg,
            todos=todos,
            viejo=lambda f: paso_a_historico(
                (f["retailer"], f["category"]), f["last_seen_at"], lecturas, al, dias, zona
            ),
        )

    # --- Solicitudes (T74) -----------------------------------------------------------------

    def _leer_busquedas(
        self, c: Connection, al: datetime, filtro: FiltroSolicitudes | None, numero: int | None
    ) -> list[Fila]:
        from oip.persistencia.busqueda import tablas as tablas_d

        cs = tablas_d.client_search
        condiciones = [cs.c.started_at <= al]
        if numero is not None:
            condiciones.append(cs.c.id == numero)
        if filtro is not None:
            if filtro.desde is not None:
                condiciones.append(cs.c.started_at >= filtro.desde)
            if filtro.hasta is not None:
                condiciones.append(cs.c.started_at <= filtro.hasta)
            if filtro.estados:
                condiciones.append(cs.c.state.in_(sorted(filtro.estados)))
        return _filas(
            c,
            select(*cs.c)
            .where(*condiciones)
            .order_by(cs.c.id.desc())
            .limit(_solicitudes.MAX_SOLICITUDES),
        )

    @staticmethod
    def _leer_opciones(
        c: Connection, numeros: list[int], *, solo_recomendadas: bool = False
    ) -> dict[int, list[Fila]]:
        from oip.persistencia.busqueda import tablas as tablas_d

        cso = tablas_d.client_search_option
        if not numeros:
            return {}
        consulta = select(*cso.c).where(cso.c.search_id.in_(numeros))
        if solo_recomendadas:
            consulta = consulta.where(cso.c.recommended.is_(True))
        salida: dict[int, list[Fila]] = {}
        for f in _filas(c, consulta.order_by(cso.c.search_id, cso.c.position)):
            salida.setdefault(f["search_id"], []).append(f)
        return salida

    @staticmethod
    def _leer_solicitudes(c: Connection, busquedas: list[Fila]) -> dict[UUID, Fila]:
        ids = sorted({b["client_request_id"] for b in busquedas})
        if not ids:
            return {}
        cr = tablas.client_request
        columnas = [cr.c[n] for n in _solicitudes.COLUMNAS_SOLICITUD]
        return {f["id"]: f for f in _filas(c, select(*columnas).where(cr.c.id.in_(ids)))}

    @staticmethod
    def _leer_observadas(c: Connection, opciones: Iterable[Fila]) -> dict[UUID, Fila]:
        """El título y el producto de cada observación de las opciones de una búsqueda."""
        ids = sorted(_solicitudes.observaciones_de(opciones))
        if not ids:
            return {}
        p, pi = tablas.product, tablas.product_identifier
        gtin = (
            select(func.min(pi.c.value))
            .where(pi.c.product_id == _O.c.product_id, pi.c.kind == "gtin")
            .scalar_subquery()
        )
        consulta = select(
            _O.c.observation_id,
            _O.c.product_id,
            _O.c.title,
            p.c.brand,
            p.c.model,
            gtin.label("gtin"),
        ).select_from(_O.outerjoin(p, p.c.id == _O.c.product_id))
        filas = _filas(c, consulta.where(_O.c.observation_id.in_(ids)))
        return {f["observation_id"]: f for f in filas}

    def solicitudes(self, filtro: FiltroSolicitudes, al: datetime) -> tuple[FilaSolicitud, ...]:
        al = _con_zona(al, "al")
        if not isinstance(filtro, FiltroSolicitudes):
            raise TypeError("filtro: se esperaba un FiltroSolicitudes")

        def tx(
            c: Connection,
        ) -> tuple[list[Fila], dict[UUID, Fila], dict[int, Fila], dict[UUID, Fila]]:
            busquedas = self._leer_busquedas(c, al, filtro, None)
            opciones = self._leer_opciones(c, [b["id"] for b in busquedas], solo_recomendadas=True)
            recomendadas = {n: fs[0] for n, fs in opciones.items()}
            observadas = self._leer_observadas(c, recomendadas.values())
            return busquedas, self._leer_solicitudes(c, busquedas), recomendadas, observadas

        busquedas, solicitudes, recomendadas, observadas = self._correr(tx)
        return _solicitudes.armar_filas(
            busquedas, solicitudes, recomendadas, observadas, lambda m: self._momento(m, al)
        )

    def _detalles(
        self,
        al: datetime,
        filtro: FiltroSolicitudes | None,
        numero: int | None,
        maximo: int | None,
    ) -> tuple[DetalleSolicitud, ...]:
        def tx(
            c: Connection,
        ) -> tuple[list[Fila], dict[int, list[Fila]], dict[UUID, Fila], dict[UUID, Fila]]:
            busquedas = self._leer_busquedas(c, al, filtro, numero)
            opciones = self._leer_opciones(c, [b["id"] for b in busquedas])
            if maximo is not None and sum(len(o) for o in opciones.values()) > maximo:
                raise DemasiadasFilas
            observadas = self._leer_observadas(c, (o for fs in opciones.values() for o in fs))
            return busquedas, opciones, self._leer_solicitudes(c, busquedas), observadas

        busquedas, opciones, solicitudes, observadas = self._correr(tx)
        return tuple(
            _solicitudes.armar_detalle(
                b,
                solicitudes.get(b["client_request_id"]),
                opciones.get(b["id"], ()),
                observadas,
                lambda m: self._momento(m, al),
            )
            for b in busquedas
        )

    def solicitudes_detalle(
        self, filtro: FiltroSolicitudes, al: datetime, maximo: int
    ) -> tuple[DetalleSolicitud, ...]:
        al = _con_zona(al, "al")
        if not isinstance(filtro, FiltroSolicitudes):
            raise TypeError("filtro: se esperaba un FiltroSolicitudes")
        if not isinstance(maximo, int) or isinstance(maximo, bool) or maximo < 1:
            raise ValueError("maximo: se esperaba un entero positivo")
        return self._detalles(al, filtro, None, maximo)

    def solicitud(self, numero: int, al: datetime) -> DetalleSolicitud | None:
        al = _con_zona(al, "al")
        if not isinstance(numero, int) or isinstance(numero, bool):
            raise TypeError("numero: se esperaba un entero")
        detalles = self._detalles(al, None, numero, None)
        return detalles[0] if detalles else None

    # --- Comunes --------------------------------------------------------------------------

    def _momento(self, utc: datetime, al: datetime) -> Momento:
        return Momento.desde(utc, self._zona, al)

    @staticmethod
    def _inicio(pagina: PedidoDePagina, al: datetime) -> int:
        return 0 if pagina.despues_de is None else leer_cursor(pagina.despues_de, al)

    def _pagina[S](
        self, filas: list[S], pagina: PedidoDePagina, al: datetime, inicio: int
    ) -> Pagina[S]:
        """``filas`` trae una más que ``pagina.limite`` si hay página siguiente."""
        hay_mas = len(filas) > pagina.limite
        return Pagina(
            filas=tuple(filas[: pagina.limite]),
            al=self._momento(al, al),
            siguiente=codificar_cursor(al, inicio + pagina.limite) if hay_mas else None,
        )

    def comercios(self) -> tuple[Codigo, ...]:
        return tuple(Codigo.de_comercio(c) for c in lista_de_comercios(self._config))
