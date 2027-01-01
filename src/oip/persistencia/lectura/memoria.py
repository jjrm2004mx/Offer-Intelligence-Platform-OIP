"""``ConsultasLecturaMemoria`` (CMP-33): el puerto de lectura sobre un ``RepositorioMemoria``.

Misma semántica que el adaptador de PostgreSQL (la comprueba la batería de contrato
``tests/test_lectura_contrato.py``): solo lee, nada posterior a ``al`` entra, la vigente sale
de ``vigentes_en_memoria`` (CMP-25) y no decide nada. Lee las filas con
``RepositorioMemoria.filas``. Sin reloj, sin red.
"""

import json
from collections.abc import Callable, Collection, Iterable, Mapping
from datetime import datetime, tzinfo
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

from oip.adquisicion.equipo import ReporteWorker
from oip.adquisicion.tipos import PRESUPUESTO_AGOTADO
from oip.catalogos import Canal, EstadoCanal, Motivo, Nivel, Resultado
from oip.configuracion import ConfiguracionVersionada
from oip.evaluacion.contexto import Referencias, RegistroEvaluacion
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
    ComparableLeido,
    Compras,
    DemandaLeida,
    DescubiertoLeido,
    DetalleArticulo,
    DetalleCarga,
    DetalleEvaluacion,
    DetalleSolicitud,
    DisponibilidadLeida,
    EstimadoLeido,
    EvaluacionDeArticulo,
    EvaluacionDeCarga,
    FilaArticulo,
    FilaCarga,
    FilaEvaluacion,
    FilaRechazo,
    FilaRevision,
    FilaSolicitud,
    Hoy,
    IdentificadorLeido,
    MsrpLeido,
    NoConvienen,
    ObservacionUsadaLeida,
    Pagina,
    PublicacionLeida,
    PuntoAmazon,
    PuntoPrecio,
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
from oip.persistencia.avisos.memoria import RepositorioAvisosMemoria
from oip.persistencia.compras import tablas as tablas_compras
from oip.persistencia.historico import (
    dias_de_vigencia,
    paso_a_historico,
    publicaciones_historicas,
    vueltas,
)
from oip.persistencia.lectura import _avisos, _descubiertos, _solicitudes
from oip.persistencia.lectura._compras import armar_compras
from oip.persistencia.lectura._hoy import (
    EN_CONTRA,
    armar_hoy,
    contar_motivos,
    contar_niveles,
    inicio_del_dia,
)
from oip.persistencia.lectura._registros import armar_resultados_reales, armar_tiendas
from oip.persistencia.repositorios import RegistroRechazo, RepositorioMemoria
from oip.persistencia.vigente import vigentes_en_memoria

__all__ = ["ConsultasLecturaMemoria"]

Fila = Mapping[str, Any]
_RANGO_NIVEL = {nivel.value: posicion for posicion, nivel in enumerate(Nivel)}
_SIN_NOMBRE = "(sin nombre)"


def _con_zona(valor: object, nombre: str) -> datetime:
    if not isinstance(valor, datetime) or valor.utcoffset() is None:
        raise TypeError(f"{nombre}: se esperaba una fecha y hora con desfase")
    return valor


def _uuid(valor: object, nombre: str) -> UUID:
    if not isinstance(valor, UUID):
        raise TypeError(f"{nombre}: se esperaba un UUID")
    return valor


def _json(valor: Any) -> Any:
    return json.loads(valor) if isinstance(valor, str) else valor


def _enlace(url: str | None) -> str | None:
    """El enlace al comercio solo si es ``http`` o ``https`` (CTR-08)."""
    if url is None:
        return None
    return url if urlsplit(url).scheme.lower() in ("http", "https") else None


def _monto(valor: Decimal | None) -> Monto | None:
    return None if valor is None else Monto.de(valor)


def _porcentaje(valor: Decimal | None) -> Porcentaje | None:
    return None if valor is None else Porcentaje.de(valor)


def _codigo(valor: str | None) -> Codigo | None:
    return None if valor is None else Codigo.de(valor)


def _codigos(valores: Iterable[str]) -> tuple[Codigo, ...]:
    return tuple(Codigo.de(v) for v in valores)


def _entero(valor: Decimal | int | None) -> int | None:
    return None if valor is None else int(valor)


def _ordenar(filas: list[Any], clave: Callable[[Any], Any], descendente: bool) -> list[Any]:
    """Orden estable por ``clave`` con los nulos al final en los dos sentidos."""
    con_valor = [f for f in filas if clave(f) is not None]
    sin_valor = [f for f in filas if clave(f) is None]
    con_valor.sort(key=clave, reverse=descendente)
    return con_valor + sin_valor


class _Vista:
    """Las filas que se leen a un instante, indexadas: lo mismo que unirían las consultas de
    PostgreSQL (``evaluation``, ``evaluation_channel``, ``listing``, ``product`` y la oferta de
    ``price_observation``)."""

    def __init__(self, repo: RepositorioMemoria, al: datetime) -> None:
        self.al = al
        self.observaciones = repo.filas(tablas.price_observation)
        self.evaluaciones = tuple(
            e for e in repo.filas(tablas.evaluation) if e["evaluated_at"] <= al
        )
        self.por_id = {e["id"]: e for e in self.evaluaciones}
        self.publicaciones = {f["id"]: f for f in repo.filas(tablas.listing)}
        self.productos = {f["id"]: f for f in repo.filas(tablas.product)}
        self.canales: dict[UUID, list[Fila]] = {}
        for canal in repo.filas(tablas.evaluation_channel):
            self.canales.setdefault(canal["evaluation_id"], []).append(canal)
        # La oferta: la observación de menor ``observed_at`` de su ``observation_id`` (como
        # ``leer_observacion``) y solo si ya había ocurrido a ``al``.
        self.ofertas: dict[UUID, Fila] = {}
        for obs in self.observaciones:
            actual = self.ofertas.get(obs["observation_id"])
            if actual is None or obs["observed_at"] < actual["observed_at"]:
                self.ofertas[obs["observation_id"]] = obs
        self.ofertas = {k: v for k, v in self.ofertas.items() if v["observed_at"] <= al}
        # DEC-356: la publicación de la ficha de Amazon más reciente de cada producto a ``al``.
        self.fichas_amazon: dict[UUID, Fila] = {}
        for ficha in repo.filas(tablas.amazon_listing_observation):
            if ficha["observed_at"] > al:
                continue
            actual = self.fichas_amazon.get(ficha["product_id"])
            if actual is None or ficha["observed_at"] > actual["observed_at"]:
                self.fichas_amazon[ficha["product_id"]] = ficha

        # DEC-357: el código de barras (GTIN) de cada producto, el menor si tiene varios.
        self.gtins: dict[UUID, str] = {}
        for i in repo.filas(tablas.product_identifier):
            if i["kind"] == "gtin":
                actual = self.gtins.get(i["product_id"])
                if actual is None or i["value"] < actual:
                    self.gtins[i["product_id"]] = i["value"]

    def gtin(self, id_producto: UUID | None) -> str | None:
        return None if id_producto is None else self.gtins.get(id_producto)

    def enlace_amazon(self, id_producto: UUID | None) -> str | None:
        ficha = None if id_producto is None else self.fichas_amazon.get(id_producto)
        publicacion = None if ficha is None else self.publicaciones.get(ficha["listing_id"])
        return None if publicacion is None else _enlace(publicacion["canonical_url"])

    def oferta(self, evaluacion: Fila) -> Fila | None:
        id_ = evaluacion["offer_observation_id"]
        return None if id_ is None else self.ofertas.get(id_)

    def canal(self, evaluacion: Fila, canal: str | None) -> Fila | None:
        return next(
            (c for c in self.canales.get(evaluacion["id"], ()) if c["channel"] == canal), None
        )

    def canal_del_nivel(self, evaluacion: Fila) -> Fila | None:
        """El canal cuyo nivel es el del aviso (S-33); sin aviso, el canal elegido."""
        return self.canal(evaluacion, evaluacion["alert_channel"] or evaluacion["chosen_channel"])


class ConsultasLecturaMemoria:
    """Implementa ``ConsultasLectura`` leyendo un ``RepositorioMemoria``. ``config`` es la
    configuración activa (PAR-02 da los comercios válidos de los filtros) y ``zona`` la de PAR-01
    (nombre IANA o ``tzinfo``) para el texto de las fechas. ``avisos`` es el repositorio de
    avisos y viajes (TAB-13 a TAB-19, T60); sin él, no hay viajes ni avisos que leer.
    ``adquisicion`` es el repositorio de la parte A (TAB-21 y TAB-29, T77); sin él, no hay
    descubiertos que leer. ``busqueda`` es el de la parte D (TAB-30 y TAB-31, T74); sin él, no
    hay solicitudes que leer. ``compras`` es ``RepositorioComprasMemoria`` (TAB-33 y TAB-34,
    T85) y ``locales``, ``RepositorioLocalesMemoria`` (TAB-35, T89)."""

    def __init__(
        self,
        repo: RepositorioMemoria,
        config: ConfiguracionVersionada,
        zona: str | tzinfo,
        *,
        avisos: RepositorioAvisosMemoria | None = None,
        adquisicion: Any = None,
        busqueda: Any = None,
        compras: Any = None,
        locales: Any = None,
    ) -> None:
        if not isinstance(repo, RepositorioMemoria):
            raise TypeError("repo: se esperaba un RepositorioMemoria")
        if avisos is not None and not isinstance(avisos, RepositorioAvisosMemoria):
            raise TypeError("avisos: se esperaba un RepositorioAvisosMemoria")
        self._repo = repo
        self._avisos = avisos
        self._adquisicion = adquisicion
        self._busqueda = busqueda
        self._compras = compras
        self._locales = locales
        self._config = config
        self._zona = ZoneInfo(zona) if isinstance(zona, str) else zona

    def __repr__(self) -> str:
        return "ConsultasLecturaMemoria()"

    def usar_configuracion(self, config: ConfiguracionVersionada) -> None:
        """La configuración que sigue activa desde ahora (DEC-361): cada lectura toma la de ese
        momento, sin reiniciar el servicio."""
        self._config = config

    # --- Evaluaciones ---------------------------------------------------------------------

    def resumen(self, al: datetime) -> Resumen:
        al = _con_zona(al, "al")
        vista = _Vista(self._repo, al)
        cargas = [c for c in self._repo.filas(tablas.load_run) if c["started_at"] <= al]
        evaluadas = [
            e
            for e in vista.evaluaciones
            if e["result"] != Resultado.RECHAZADA_VALIDACION.value
            and e["previous_evaluation_id"] is None
        ]
        abiertas = self._activas(vista, {Resultado.NIVEL_ASIGNADO})
        ultimo = max((o["observed_at"] for o in vista.ofertas.values()), default=None)
        return Resumen(
            cargados=sum(c["loaded"] for c in cargas),
            rechazados=sum(c["rejected"] for c in cargas),
            evaluadas=len(evaluadas),
            abiertas=len(abiertas),
            ultimo_dato=None if ultimo is None else self._momento(ultimo, al),
            por_nivel=contar_niveles(vista.por_id[id_]["alert_level"] for id_ in abiertas),
        )

    def _historicas(self, al: datetime) -> frozenset[UUID]:
        """Las publicaciones que ya no aparecen en las ofertas (DEC-385)."""
        if self._adquisicion is None:
            return frozenset()
        from oip.persistencia.adquisicion import tablas as tablas_a

        return publicaciones_historicas(
            self._adquisicion.filas(tablas_a.discovered_item),
            (
                (o["listing_id"], o["observed_at"])
                for o in self._repo.filas(tablas.price_observation)
            ),
            self._adquisicion.filas(tablas_a.discovery_page),
            al,
            dias_de_vigencia(self._config.contenido),
            ZoneInfo(self._config.contenido.general.timezone),
        )

    def _activas(self, vista: _Vista, resultados: set[Resultado] | None) -> tuple[UUID, ...]:
        """Las vigentes sin las que pasaron a histórico."""
        fuera = self._historicas(vista.al)
        return tuple(
            id_
            for id_ in vigentes_en_memoria(
                vista.evaluaciones, vista.observaciones, vista.al, resultados=resultados
            )
            if vista.por_id[id_]["listing_id"] not in fuera
        )

    def no_convienen(self, al: datetime) -> NoConvienen:
        al = _con_zona(al, "al")
        vista = _Vista(self._repo, al)
        en_contra = self._activas(vista, set(EN_CONTRA))
        filas = (vista.por_id[id_] for id_ in en_contra)
        return contar_motivos((e["result"], e["reasons"], 1) for e in filas)

    def reporte_worker(self) -> ReporteWorker | None:
        filas = () if self._adquisicion is None else self._adquisicion.filas(tablas_a.worker_report)
        return reporte_de_fila(filas[0]) if filas else None

    def hoy(self, al: datetime) -> Hoy:
        al = _con_zona(al, "al")
        cfg = self._config.contenido
        inicio = inicio_del_dia(al, cfg)
        vista = _Vista(self._repo, al)

        def vigentes(resultado: Resultado) -> tuple[UUID, ...]:
            return self._activas(vista, {resultado})

        def de_a(tabla: Any, campo: str) -> list[Fila]:
            filas = () if self._adquisicion is None else self._adquisicion.filas(tabla)
            return [f for f in filas if f[campo] <= al]

        abiertas = []
        for id_ in vigentes(Resultado.NIVEL_ASIGNADO):
            e = vista.por_id[id_]
            canal = vista.canal(e, e["chosen_channel"])
            abiertas.append(
                (id_, e["alert_level"], None if canal is None else canal["total_profit"])
            )
        activa = self._repo.version_configuracion_activa(al)
        paginas = [f["received_at"] for f in de_a(tablas_a.discovery_page, "received_at")]
        latidos = [
            f["seen_at"] for f in de_a(tablas_a.worker_heartbeat, "seen_at") if f["accepted"]
        ]
        observadas = [o["observed_at"] for o in vista.observaciones if o["observed_at"] <= al]
        return armar_hoy(
            al=al,
            cfg=cfg,
            momento=lambda m: self._momento(m, al),
            abiertas=abiertas,
            en_revision=len(vigentes(Resultado.REVISION_MANUAL)),
            descubiertos_hoy=sum(
                1
                for f in de_a(tablas_a.discovered_item, "last_seen_at")
                if f["last_seen_at"] >= inicio and f["passes_prefilter"]
            ),
            ultima_pagina=max(paginas, default=None),
            ultimo_dato=max(observadas, default=None),
            worker_visto=max(latidos, default=None),
            trabajos=[
                f for f in de_a(tablas_a.crawl_job, "created_at") if f["created_at"] >= inicio
            ],
            agotados={
                f["retailer"]
                for f in de_a(tablas_a.crawl_log, "at")
                if f["at"] >= inicio and f["error_code"] == PRESUPUESTO_AGOTADO
            },
            pausas=de_a(tablas_a.retailer_pause, "started_at"),
            configuracion=None if activa is None else self._leida(activa, al),
        )

    def evaluaciones(
        self, filtro: FiltroEvaluaciones, orden: Orden, pagina: PedidoDePagina, al: datetime
    ) -> Pagina[FilaEvaluacion]:
        al = _con_zona(al, "al")
        filas = self._filas_evaluaciones(filtro, orden, al)
        return self._pagina(filas, pagina, al)

    def evaluaciones_todas(
        self, filtro: FiltroEvaluaciones, orden: Orden, al: datetime, maximo: int
    ) -> tuple[FilaEvaluacion, ...]:
        al = _con_zona(al, "al")
        if not isinstance(maximo, int) or isinstance(maximo, bool) or maximo < 1:
            raise ValueError("maximo: se esperaba un entero positivo")
        filas = self._filas_evaluaciones(filtro, orden, al)
        if len(filas) > maximo:
            raise DemasiadasFilas
        return tuple(filas)

    def _filas_evaluaciones(
        self, filtro: FiltroEvaluaciones, orden: Orden, al: datetime
    ) -> list[FilaEvaluacion]:
        filtro.validar_comercios(self._config)
        orden.validar(CLAVES_EVALUACIONES)
        vista = _Vista(self._repo, al)
        if filtro.vista == "vigentes":
            vigentes = set(self._activas(vista, {Resultado(r) for r in filtro.resultados} or None))
            candidatas = [e for e in vista.evaluaciones if e["id"] in vigentes]
        else:
            candidatas = [
                e
                for e in vista.evaluaciones
                if e["listing_id"] is not None
                and (not filtro.resultados or e["result"] in filtro.resultados)
            ]
        elegidas = [e for e in candidatas if self._cumple(e, filtro, vista)]
        elegidas.sort(key=lambda e: e["id"])
        for clave, descendente in reversed(orden.claves):
            elegidas = _ordenar(elegidas, lambda e, c=clave: self._clave(c, e, vista), descendente)
        return self._con_viaje_y_aviso([self._fila_evaluacion(e, vista) for e in elegidas], vista)

    @staticmethod
    def _cumple(e: Fila, f: FiltroEvaluaciones, vista: _Vista) -> bool:
        publicacion = vista.publicaciones[e["listing_id"]]
        producto = vista.productos[e["product_id"]]
        return (
            (f.desde is None or e["evaluated_at"] >= f.desde)
            and (f.hasta is None or e["evaluated_at"] <= f.hasta)
            and (not f.niveles or e["alert_level"] in f.niveles)
            and (not f.canales or e["chosen_channel"] in f.canales)
            and (not f.comercios or publicacion["retailer_code"] in f.comercios)
            and (not f.categorias or producto["category"] in f.categorias)
            and (not f.calidades or e["price_quality"] in f.calidades)
            and (not f.confianzas or e["confidence"] in f.confianzas)
            and (not f.motivos or bool(f.motivos & set(e["reasons"])))
            and (f.ya_no_recomendada is None or e["no_longer_recommended"] == f.ya_no_recomendada)
        )

    @staticmethod
    def _clave(clave: str, e: Fila, vista: _Vista, desde: datetime | None = None) -> Any:
        """El valor por el que ordena ``clave``: rendimiento, ganancia y margen son los del canal
        del nivel (design.md §4); el nivel, su posición en ``Nivel`` (el más alto primero)."""
        canal = vista.canal_del_nivel(e)
        match clave:
            case "nivel":
                return _RANGO_NIVEL.get(e["alert_level"])
            case "rendimiento":
                return None if canal is None else canal["monthly_yield_pct"]
            case "ganancia":
                return None if canal is None else canal["total_profit"]
            case "margen_pct":
                return None if canal is None else canal["adjusted_margin_pct"]
            case "descuento":
                return e["real_discount"]
            case "observada":
                oferta = vista.oferta(e)
                return None if oferta is None else oferta["observed_at"]
            case "evaluada":
                return e["evaluated_at"]
            case "nivel_calculado":
                niveles = [
                    _RANGO_NIVEL[c["calculated_level"]]
                    for c in vista.canales.get(e["id"], ())
                    if c["calculated_level"] is not None
                ]
                return min(niveles, default=None)
            case "desde":
                return desde
        raise AssertionError("clave de orden sin validar")  # pragma: no cover

    def _fila_evaluacion(self, e: Fila, vista: _Vista) -> FilaEvaluacion:
        publicacion = vista.publicaciones[e["listing_id"]]
        oferta = vista.oferta(e)
        elegido = e["chosen_channel"]
        canales = {
            c["channel"]: self._canal(c, c["channel"] == elegido)
            for c in vista.canales.get(e["id"], ())
        }
        return FilaEvaluacion(
            id=e["id"],
            producto=_nombre(vista.productos[e["product_id"]], oferta),
            comercio=Codigo.de_comercio(publicacion["retailer_code"]),
            sucursal=publicacion["store_code"],
            precio=None if oferta is None else Monto.de(oferta["price"]),
            descuento_real=_porcentaje(e["real_discount"]),
            resultado=Codigo.de(e["result"]),
            nivel=_codigo(e["alert_level"]),
            canal_del_nivel=_codigo(e["alert_channel"]),
            canal_elegido=_codigo(elegido),
            amazon=canales.get(Canal.AMAZON.value),
            local=canales.get(Canal.LOCAL.value),
            calidad_precio=_codigo(e["price_quality"]),
            confianza=_codigo(e["confidence"]),
            motivo_principal=_codigo(e["main_reason"]),
            marcas=_codigos(e["marks"]),
            ya_no_recomendada=e["no_longer_recommended"],
            observada=None if oferta is None else self._momento(oferta["observed_at"], vista.al),
            evaluada=self._momento(e["evaluated_at"], vista.al),
            enlace_comercio=_enlace(publicacion["canonical_url"]),
            antes=None if oferta is None else _monto(oferta["was_price"]),
            enlace_amazon=vista.enlace_amazon(e["product_id"]),
            gtin=vista.gtin(e["product_id"]),
            titulo=None if oferta is None else oferta["title"],
            categoria=_codigo(vista.productos[e["product_id"]]["category"]),
            costo_compra=_monto(e["purchase_cost"]),
        )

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

    # --- Revisión manual ------------------------------------------------------------------

    def revision_manual(
        self, filtro: FiltroRevision, orden: Orden, pagina: PedidoDePagina, al: datetime
    ) -> Pagina[FilaRevision]:
        al = _con_zona(al, "al")
        filtro.validar_comercios(self._config)
        orden.validar(CLAVES_REVISION)
        vista = _Vista(self._repo, al)
        vigentes = set(self._activas(vista, {Resultado.REVISION_MANUAL}))
        desde = {id_: self._desde_revision(vista.por_id[id_], vista) for id_ in vigentes}
        elegidas = [
            e
            for e in vista.evaluaciones
            if e["id"] in vigentes and self._cumple_revision(e, filtro, vista)
        ]
        elegidas.sort(key=lambda e: e["id"])
        for clave, descendente in reversed(orden.claves):
            elegidas = _ordenar(
                elegidas, lambda e, c=clave: self._clave(c, e, vista, desde[e["id"]]), descendente
            )
        filas = [self._fila_revision(e, vista, desde[e["id"]]) for e in elegidas]
        return self._pagina(filas, pagina, al)

    @staticmethod
    def _cumple_revision(e: Fila, f: FiltroRevision, vista: _Vista) -> bool:
        por_revisar = {
            c["channel"]
            for c in vista.canales.get(e["id"], ())
            if c["state"] == EstadoCanal.POR_REVISAR.value
        }
        return (
            (not f.motivos or bool(f.motivos & set(e["reasons"])))
            and (
                not f.comercios
                or vista.publicaciones[e["listing_id"]]["retailer_code"] in f.comercios
            )
            and (not f.categorias or vista.productos[e["product_id"]]["category"] in f.categorias)
            and (not f.canales_por_revisar or bool(f.canales_por_revisar & por_revisar))
        )

    @staticmethod
    def _desde_revision(e: Fila, vista: _Vista) -> datetime:
        """``evaluated_at`` de la primera evaluación de su cadena que ya era
        ``REVISION_MANUAL`` (por ``previous_evaluation_id``)."""
        inicio = e["evaluated_at"]
        anterior = vista.por_id.get(e["previous_evaluation_id"])
        while anterior is not None and anterior["result"] == Resultado.REVISION_MANUAL.value:
            inicio = anterior["evaluated_at"]
            anterior = vista.por_id.get(anterior["previous_evaluation_id"])
        return inicio

    def _fila_revision(self, e: Fila, vista: _Vista, desde: datetime) -> FilaRevision:
        publicacion = vista.publicaciones[e["listing_id"]]
        oferta = vista.oferta(e)
        canales = {c["channel"]: c for c in vista.canales.get(e["id"], ())}
        calculado = self._clave("nivel_calculado", e, vista)
        principal = e["main_reason"]
        return FilaRevision(
            id=e["id"],
            producto=_nombre(vista.productos[e["product_id"]], oferta),
            comercio=Codigo.de_comercio(publicacion["retailer_code"]),
            sucursal=publicacion["store_code"],
            precio=None if oferta is None else Monto.de(oferta["price"]),
            motivo_principal=_codigo(principal),
            motivos=_codigos(e["reasons"]),
            marcas=_codigos(e["marks"]),
            nivel_calculado=None if calculado is None else Codigo.de(list(Nivel)[calculado]),
            canales_por_revisar=_codigos(
                c["channel"]
                for c in canales.values()
                if c["state"] == EstadoCanal.POR_REVISAR.value
            ),
            amazon=self._canal_o_none(canales.get(Canal.AMAZON.value)),
            local=self._canal_o_none(canales.get(Canal.LOCAL.value)),
            que_la_resolveria=None
            if principal is None
            else textos.que_la_resolveria(Motivo(principal)),
            desde=self._momento(desde, vista.al),
            evaluada=self._momento(e["evaluated_at"], vista.al),
            enlace_comercio=_enlace(publicacion["canonical_url"]),
            titulo=None if oferta is None else oferta["title"],
            categoria=_codigo(vista.productos[e["product_id"]]["category"]),
        )

    def _canal_o_none(self, c: Fila | None) -> CanalLeido | None:
        return None if c is None else self._canal(c, False)

    # --- Detalle --------------------------------------------------------------------------

    def evaluacion(self, id: UUID, *, al: datetime | None = None) -> DetalleEvaluacion | None:
        id = _uuid(id, "id")
        limite = None if al is None else _con_zona(al, "al")
        fila = next((e for e in self._repo.filas(tablas.evaluation) if e["id"] == id), None)
        if fila is None or (limite is not None and fila["evaluated_at"] > limite):
            return None
        referencia = limite or fila["evaluated_at"]
        vista = _Vista(self._repo, referencia)
        registro = self._repo.leer_evaluacion(id)
        if isinstance(registro, RegistroRechazo):
            return self._detalle_rechazo(registro, referencia)
        if not isinstance(registro, RegistroEvaluacion):
            return None
        return self._detalle(registro, fila, vista, limite)

    def _detalle_rechazo(self, r: RegistroRechazo, referencia: datetime) -> DetalleEvaluacion:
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
            configuracion=self._version(r.id_version_configuracion, referencia),
            versiones_rn=tuple(sorted(r.versiones_rn.items())),
            id_anterior=None,
            id_siguiente=None,
            referencias_cambiadas=(),
            ya_no_recomendada=False,
            id_carga=r.id_carga,
            renglon=r.renglon,
        )

    def _detalle(
        self, r: RegistroEvaluacion, e: Fila, vista: _Vista, limite: datetime | None
    ) -> DetalleEvaluacion:
        referencia = vista.al
        publicacion = self._repo_fila(tablas.listing, r.id_publicacion)
        producto = self._repo_fila(tablas.product, r.id_producto)
        oferta = vista.oferta(e)
        canales = tuple(
            self._canal(c, c["channel"] == e["chosen_channel"])
            for c in sorted(
                vista.canales.get(r.id, ()), key=lambda c: list(Canal).index(Canal(c["channel"]))
            )
        )
        siguientes = [
            x["id"]
            for x in self._repo.filas(tablas.evaluation)
            if x["previous_evaluation_id"] == r.id
            and (limite is None or x["evaluated_at"] <= limite)
        ]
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
            en_una_frase=self._en_una_frase(r, vista, oferta),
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
            configuracion=self._version(r.id_version_configuracion, referencia),
            versiones_rn=tuple(sorted(r.versiones_rn.items())),
            id_anterior=r.id_evaluacion_anterior,
            id_siguiente=min(siguientes, default=None),
            referencias_cambiadas=_codigos(c.value for c in r.referencias_cambiadas),
            ya_no_recomendada=r.ya_no_recomendado,
            id_carga=r.id_carga,
            renglon=None,
            antes=None if oferta is None else _monto(oferta["was_price"]),
            enlace_amazon=vista.enlace_amazon(r.id_producto),
            gtin=vista.gtin(r.id_producto),
            titulo=None if oferta is None else oferta["title"],
            categoria=None if producto is None else _codigo(producto["category"]),
            id_producto=r.id_producto,
            datos_de=None
            if r.entrada.recalculado_en is None
            else self._momento(r.entrada.instante, referencia),
        )

    def _en_una_frase(
        self, r: RegistroEvaluacion, vista: _Vista, oferta: Fila | None
    ) -> str | None:
        """ "En una frase" con cifras guardadas; sin alguna de ellas, ``None``."""
        elegido = (
            None
            if r.canal_elegido is None
            else vista.canal(vista.por_id[r.id], r.canal_elegido.value)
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

    def _repo_fila(self, tabla: Any, id_: UUID | None) -> Fila | None:
        if id_ is None:
            return None
        return next((f for f in self._repo.filas(tabla) if f["id"] == id_), None)

    def entrada(self, id: UUID) -> Mapping[str, Any] | None:
        id = _uuid(id, "id")
        fila = next((e for e in self._repo.filas(tablas.evaluation) if e["id"] == id), None)
        if fila is None or fila["input_snapshot"] is None:
            return None
        return _json(fila["input_snapshot"])

    # --- Cargas ---------------------------------------------------------------------------

    def cargas(
        self, filtro: FiltroCargas, pagina: PedidoDePagina, al: datetime
    ) -> Pagina[FilaCarga]:
        al = _con_zona(al, "al")
        versiones = self._versiones()
        elegidas = [
            c
            for c in self._repo.filas(tablas.load_run)
            if c["started_at"] <= al
            and (filtro.desde is None or c["started_at"] >= filtro.desde)
            and (filtro.hasta is None or c["started_at"] <= filtro.hasta)
            and (filtro.con_rechazos is None or (c["rejected"] > 0) == filtro.con_rechazos)
            and (not filtro.formatos or c["format"] in filtro.formatos)
        ]
        elegidas.sort(key=lambda c: (c["started_at"], c["id"]), reverse=True)
        return self._pagina([self._fila_carga(c, versiones, al) for c in elegidas], pagina, al)

    def carga(self, id: UUID, *, al: datetime | None = None) -> DetalleCarga | None:
        id = _uuid(id, "id")
        limite = None if al is None else _con_zona(al, "al")
        fila = next((c for c in self._repo.filas(tablas.load_run) if c["id"] == id), None)
        if fila is None or (limite is not None and fila["started_at"] > limite):
            return None
        referencia = limite or fila["finished_at"] or fila["started_at"]
        rechazos = sorted(
            (r for r in self._repo.filas(tablas.load_rejection) if r["load_run_id"] == id),
            key=lambda r: r["line_number"],
        )
        evaluaciones = sorted(
            (
                e
                for e in self._repo.filas(tablas.evaluation)
                if e["load_run_id"] == id and (limite is None or e["evaluated_at"] <= limite)
            ),
            key=lambda e: (e["evaluated_at"], e["id"]),
        )
        if limite is None:
            referencia = max([referencia, *(e["evaluated_at"] for e in evaluaciones)])
        por_motivo = _json(fila["rejected_by_reason"])
        productos = {p["id"]: p for p in self._repo.filas(tablas.product)}
        return DetalleCarga(
            carga=self._fila_carga(fila, self._versiones(), referencia),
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
                    producto=None
                    if e["product_id"] is None
                    else _nombre(productos[e["product_id"]], None),
                    nivel=_codigo(e["alert_level"]),
                    motivo_principal=_codigo(e["main_reason"]),
                )
                for e in evaluaciones
            ),
        )

    def _versiones(self) -> dict[int, str]:
        return {v["id"]: v["version"] for v in self._repo.filas(tablas.config_version)}

    def _fila_carga(self, c: Fila, versiones: Mapping[int, str], al: datetime) -> FilaCarga:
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
            version_configuracion=versiones.get(c["config_version_id"]),
        )

    # --- Configuración --------------------------------------------------------------------

    def configuracion(
        self, id: int, *, al: datetime | None = None
    ) -> VersionConfiguracionLeida | None:
        if not isinstance(id, int) or isinstance(id, bool):
            raise TypeError("id: se esperaba un entero")
        limite = None if al is None else _con_zona(al, "al")
        version = self._repo.version_configuracion(id)
        if version is None or (limite is not None and version.cargada_en > limite):
            return None
        return self._leida(version, limite or version.cargada_en)

    def _version(self, id_: int | None, referencia: datetime) -> VersionConfiguracionLeida | None:
        version = None if id_ is None else self._repo.version_configuracion(id_)
        return None if version is None else self._leida(version, referencia)

    def _leida(self, version: Any, referencia: datetime) -> VersionConfiguracionLeida:
        return VersionConfiguracionLeida(
            id=version.id,
            version=version.configuracion.version,
            huella=version.configuracion.sha256,
            cargada=self._momento(version.cargada_en, referencia),
        )

    # --- Artículos (T47) ------------------------------------------------------------------

    def articulos(
        self, filtro: FiltroArticulos, orden: Orden, pagina: PedidoDePagina, al: datetime
    ) -> Pagina[FilaArticulo]:
        al = _con_zona(al, "al")
        motor, ids = self._ids_articulos(filtro, orden, al)
        return self._pagina([motor.fila(i) for i in ids], pagina, al)

    def articulos_todos(
        self, filtro: FiltroArticulos, orden: Orden, al: datetime, maximo: int
    ) -> tuple[FilaArticulo, ...]:
        al = _con_zona(al, "al")
        if not isinstance(maximo, int) or isinstance(maximo, bool) or maximo < 1:
            raise ValueError("maximo: se esperaba un entero positivo")
        motor, ids = self._ids_articulos(filtro, orden, al)
        if len(ids) > maximo:
            raise DemasiadasFilas
        return tuple(motor.fila(i) for i in ids)

    def _ids_articulos(
        self, filtro: FiltroArticulos, orden: Orden, al: datetime
    ) -> tuple["_MotorArticulos", list[UUID]]:
        filtro.validar_comercios(self._config)
        orden.validar(CLAVES_ARTICULOS)
        motor = self._motor_articulos(al)
        return motor, motor.ids(filtro, orden)

    def articulo(self, id: UUID, al: datetime) -> DetalleArticulo | None:
        id = _uuid(id, "id")
        al = _con_zona(al, "al")
        motor = self._motor_articulos(al)
        if not motor.visible(id):
            return None
        referencias = {}
        for id_evaluacion in motor.ultimas_evaluaciones(id):
            registro = self._repo.leer_evaluacion(id_evaluacion)
            referencias[id_evaluacion] = (
                _referencias(registro.referencias)
                if isinstance(registro, RegistroEvaluacion)
                else None
            )
        return motor.detalle(id, referencias)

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
        motor = self._motor_articulos(al)
        if not motor.visible(id):
            return None
        publicaciones = set(motor.publicaciones(id))
        filas = [
            f
            for f in self._repo.filas(tablas.price_observation)
            if f["listing_id"] in publicaciones and _en_rango(f["observed_at"], desde, hasta, al)
        ]
        return motor.series_precios(id, filas, comercio)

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
        motor = self._motor_articulos(al)
        if not motor.visible(id):
            return None
        publicaciones = set(motor.publicaciones(id))
        filas = [
            f
            for f in self._repo.filas(tablas.availability_observation)
            if f["listing_id"] in publicaciones and _en_rango(f["observed_at"], desde, hasta, al)
        ]
        return motor.series_disponibilidad(id, filas, comercio)

    def amazon(
        self, id: UUID, desde: datetime | None, hasta: datetime | None, al: datetime
    ) -> tuple[PuntoAmazon, ...] | None:
        id = _uuid(id, "id")
        al = _con_zona(al, "al")
        validar_serie(desde, hasta, None, self._config)
        motor = self._motor_articulos(al)
        if not motor.visible(id):
            return None
        filas = [
            f
            for f in self._repo.filas(tablas.amazon_listing_observation)
            if f["product_id"] == id and _en_rango(f["observed_at"], desde, hasta, al)
        ]
        return motor.puntos_amazon(filas)

    def capturas(self, id: UUID, al: datetime) -> CapturasArticulo | None:
        id = _uuid(id, "id")
        al = _con_zona(al, "al")
        motor = self._motor_articulos(al)
        if not motor.visible(id):
            return None

        def del_producto(tabla: Any) -> list[Fila]:
            return [
                f
                for f in self._repo.filas(tabla)
                if f["product_id"] == id and f["captured_at"] <= al
            ]

        categoria = motor.categoria(id)
        demanda = [
            f
            for f in self._repo.filas(tablas.local_demand)
            if categoria is not None and f["category"] == categoria and f["captured_at"] <= al
        ]
        puestos = [
            f
            for f in (() if self._locales is None else self._locales.filas())
            if f["recorded_at"] <= al
        ]
        return motor.capturas(
            del_producto(tablas.local_comparable),
            del_producto(tablas.local_estimate),
            del_producto(tablas.msrp_capture),
            demanda,
            [f for f in puestos if f["product_id"] == id],
            ultimo_tipo_de_cambio(puestos),
        )

    def _motor_articulos(self, al: datetime) -> "_MotorArticulos":
        """Lo que se ve a ``al``: la última observación de precio y de disponibilidad de cada
        publicación y las evaluaciones, con la vigente de cada publicación."""
        ultimas: dict[UUID, Fila] = {}
        for f in self._repo.filas(tablas.price_observation):
            if f["observed_at"] <= al:
                _quedarse_con_la_ultima(ultimas, f)
        disponibilidades: dict[UUID, Fila] = {}
        for f in self._repo.filas(tablas.availability_observation):
            if f["observed_at"] <= al:
                _quedarse_con_la_ultima(disponibilidades, f)
        todas = self._repo.filas(tablas.evaluation)
        ids_vigentes = set(
            vigentes_en_memoria(todas, self._repo.filas(tablas.price_observation), al)
        )
        return _MotorArticulos(
            al=al,
            momento=self._momento,
            productos={f["id"]: f for f in self._repo.filas(tablas.product)},
            identificadores=self._repo.filas(tablas.product_identifier),
            publicaciones={f["id"]: f for f in self._repo.filas(tablas.listing)},
            ultimas=ultimas,
            disponibilidades=disponibilidades,
            evaluaciones=[
                e
                for e in todas
                if e["evaluated_at"] <= al
                and e["product_id"] is not None
                and e["result"] != Resultado.RECHAZADA_VALIDACION.value
            ],
            vigentes=[e for e in todas if e["id"] in ids_vigentes],
            de_clientes=self._de_clientes(al),
        )

    def _de_clientes(self, al: datetime) -> set[UUID]:
        """Los productos con un precio que entregó un ``REQUEST`` y ninguna publicación
        descubierta en una página de ofertas."""
        if self._adquisicion is None:
            return set()
        from oip.adquisicion.tipos import TipoTrabajo

        a = self._adquisicion
        pedidos = {
            f["id"] for f in a.filas(tablas_a.crawl_job) if f["kind"] == TipoTrabajo.REQUEST.value
        }
        cargas = {
            f["load_run_id"]
            for f in a.filas(tablas_a.worker_receipt)
            if f["crawl_job_id"] in pedidos and f["load_run_id"] is not None
        }
        descubiertas = {
            f["listing_id"]
            for f in a.filas(tablas_a.discovered_item)
            if f["listing_id"] is not None and f["first_seen_at"] <= al
        }
        precios = [f for f in self._repo.filas(tablas.price_observation) if f["observed_at"] <= al]
        return {f["product_id"] for f in precios if f["load_run_id"] in cargas} - {
            f["product_id"] for f in precios if f["listing_id"] in descubiertas
        }

    # --- Registros de Jesús (T53) -------------------------------------------------------

    def resultados_reales(self, al: datetime) -> tuple[ResultadoRealLeido, ...]:
        al = _con_zona(al, "al")
        canal_elegido = {
            e["id"]: e["chosen_channel"]
            for e in self._repo.filas(tablas.evaluation)
            if e["evaluated_at"] <= al
        }
        filas = [f for f in self._repo.filas(tablas.opportunity_outcome) if f["captured_at"] <= al]
        return armar_resultados_reales(filas, canal_elegido, lambda m: self._momento(m, al))

    def oferta(self, id_: UUID, al: datetime) -> FilaEvaluacion | None:
        al = _con_zona(al, "al")
        return self._filas_por_id({id_}, _Vista(self._repo, al)).get(id_)

    def compras(self, al: datetime) -> Compras:
        al = _con_zona(al, "al")

        def vigentes(tabla: Any) -> list[Fila]:
            filas = () if self._compras is None else self._compras.filas(tabla)
            return [
                f
                for f in filas
                if f["recorded_at"] <= al and (f["removed_at"] is None or f["removed_at"] > al)
            ]

        compras = vigentes(tablas_compras.purchase)
        ids = {f["evaluation_id"] for f in compras}
        return armar_compras(
            compras,
            vigentes(tablas_compras.purchase_sale),
            self._filas_por_id(ids, _Vista(self._repo, al)) if ids else {},
            lambda m: self._momento(m, al),
        )

    def tiendas(self, al: datetime) -> tuple[TiendaLeida, ...]:
        al = _con_zona(al, "al")
        filas = [
            f
            for f in self._repo.filas(tablas.store_visit)
            if f["captured_at"] <= al and f["visited_at"] <= al
        ]
        return armar_tiendas(filas, self._config, lambda m: self._momento(m, al))

    # --- Viajes y avisos (T60) ------------------------------------------------------------

    def _filas_de(self, tabla: Any) -> tuple[Fila, ...]:
        return () if self._avisos is None else self._avisos.filas(tabla)

    def _por_id(self, tabla: Any, clave: str = "id") -> dict[UUID, Fila]:
        return {f[clave]: f for f in self._filas_de(tabla)}

    def _estados_vigentes(self, vista: _Vista) -> dict[UUID, Fila]:
        vigentes = vigentes_en_memoria(
            vista.evaluaciones,
            vista.observaciones,
            vista.al,
            resultados={Resultado.NIVEL_ASIGNADO},
        )
        return _avisos.estados_vigentes(
            self._filas_de(tablas_avisos.trip_state), vigentes, vista.al
        )

    def _con_viaje_y_aviso(
        self, filas: list[FilaEvaluacion], vista: _Vista
    ) -> list[FilaEvaluacion]:
        if self._avisos is None:
            return filas
        return _avisos.con_viaje_y_aviso(
            filas,
            self._estados_vigentes(vista),
            self._por_id(tablas_avisos.alert_decision, "evaluation_id"),
            self._por_id(tablas_avisos.alert),
            vista.al,
            lambda m: self._momento(m, vista.al),
        )

    def _filas_por_id(self, ids: set[UUID], vista: _Vista) -> dict[UUID, FilaEvaluacion]:
        return {
            e["id"]: self._fila_evaluacion(e, vista)
            for e in vista.evaluaciones
            if e["id"] in ids and e["listing_id"] is not None
        }

    def viajes(self, al: datetime) -> Viajes:
        al = _con_zona(al, "al")
        vista = _Vista(self._repo, al)
        estados = self._estados_vigentes(vista)
        return _avisos.armar_viajes(
            estados,
            self._por_id(tablas_avisos.trip),
            self._filas_por_id(_avisos.ids_de_viajes(estados), vista),
            al,
            lambda m: self._momento(m, al),
        )

    def avisos_no_entregados(self, al: datetime) -> tuple[AvisoNoEntregado, ...]:
        al = _con_zona(al, "al")
        avisos = _avisos.no_entregados(self._filas_de(tablas_avisos.alert), al)
        ids_avisos = {a["id"] for a in avisos}
        decisiones = [
            d for d in self._filas_de(tablas_avisos.alert_decision) if d["alert_id"] in ids_avisos
        ]
        vista = _Vista(self._repo, al)
        filas = self._filas_por_id({d["evaluation_id"] for d in decisiones}, vista)
        return _avisos.armar_no_entregados(
            avisos, decisiones, filas, lambda m: self._momento(m, al)
        )

    def avisos_de_tienda(self, al: datetime) -> tuple[AvisoDeTiendaLeido, ...]:
        al = _con_zona(al, "al")
        return _avisos.armar_avisos_de_tienda(
            self._filas_de(tablas_avisos.store_notice),
            self._por_id(tablas_avisos.alert),
            self._config,
            al,
            lambda m: self._momento(m, al),
        )

    # --- Descubiertos (T77) ----------------------------------------------------------------

    def descubiertos(self, al: datetime, *, todos: bool = False) -> tuple[DescubiertoLeido, ...]:
        al = _con_zona(al, "al")
        if self._adquisicion is None:
            return ()
        from oip.adquisicion.tipos import EstadoTrabajo, TipoTrabajo
        from oip.persistencia.adquisicion import tablas as tablas_a

        filas = [
            f for f in self._adquisicion.filas(tablas_a.discovered_item) if f["first_seen_at"] <= al
        ]
        abiertos = [
            (f["retailer"], f["target"], f["store_code"])
            for f in self._adquisicion.filas(tablas_a.crawl_job)
            if f["kind"] == TipoTrabajo.TRACK.value
            and f["state"]
            in (
                EstadoTrabajo.PENDIENTE.value,
                EstadoTrabajo.TOMADO.value,
                EstadoTrabajo.REINTENTO.value,
            )
            and f["created_at"] <= al
        ]
        cfg = self._config.contenido
        lecturas = vueltas(self._adquisicion.filas(tablas_a.discovery_page), al)
        dias, zona = dias_de_vigencia(cfg), ZoneInfo(cfg.general.timezone)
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

    def _busquedas(self, filtro: FiltroSolicitudes, al: datetime) -> list[Fila]:
        if self._busqueda is None:
            return []
        from oip.persistencia.busqueda import tablas as tablas_d

        if not isinstance(filtro, FiltroSolicitudes):
            raise TypeError("filtro: se esperaba un FiltroSolicitudes")
        filas = [
            f
            for f in self._busqueda.filas(tablas_d.client_search)
            if _solicitudes.cumple(f, filtro, al)
        ]
        filas.sort(key=lambda f: -f["id"])
        return filas[: _solicitudes.MAX_SOLICITUDES]

    def _opciones_de(self, numeros: set[int]) -> dict[int, list[Fila]]:
        from oip.persistencia.busqueda import tablas as tablas_d

        salida: dict[int, list[Fila]] = {}
        for f in self._busqueda.filas(tablas_d.client_search_option):
            if f["search_id"] in numeros:
                salida.setdefault(f["search_id"], []).append(f)
        return salida

    def _solicitudes_de(self, busquedas: list[Fila]) -> dict[UUID, Fila]:
        ids = {b["client_request_id"] for b in busquedas}
        return {
            f["id"]: {c: f[c] for c in _solicitudes.COLUMNAS_SOLICITUD}
            for f in self._repo.filas(tablas.client_request)
            if f["id"] in ids
        }

    def _observadas_de(self, opciones: Iterable[Fila]) -> dict[UUID, Fila]:
        """El título y el producto de cada observación de las opciones de una búsqueda."""
        ids = _solicitudes.observaciones_de(opciones)
        productos = {f["id"]: f for f in self._repo.filas(tablas.product)}
        gtins: dict[UUID, str] = {}
        for f in self._repo.filas(tablas.product_identifier):
            if f["kind"] == "gtin":
                gtins[f["product_id"]] = min(f["value"], gtins.get(f["product_id"], f["value"]))
        salida: dict[UUID, Fila] = {}
        for f in self._repo.filas(tablas.price_observation):
            if f["observation_id"] not in ids:
                continue
            producto = productos.get(f["product_id"], {})
            salida[f["observation_id"]] = {
                "product_id": f["product_id"],
                "title": f["title"],
                "brand": producto.get("brand"),
                "model": producto.get("model"),
                "gtin": gtins.get(f["product_id"]),
            }
        return salida

    def solicitudes(self, filtro: FiltroSolicitudes, al: datetime) -> tuple[FilaSolicitud, ...]:
        al = _con_zona(al, "al")
        busquedas = self._busquedas(filtro, al)
        if not busquedas:
            return ()
        opciones = self._opciones_de({b["id"] for b in busquedas})
        recomendadas = {n: o for n, fs in opciones.items() for o in fs if o["recommended"]}
        return _solicitudes.armar_filas(
            busquedas,
            self._solicitudes_de(busquedas),
            recomendadas,
            self._observadas_de(recomendadas.values()),
            lambda m: self._momento(m, al),
        )

    def solicitudes_detalle(
        self, filtro: FiltroSolicitudes, al: datetime, maximo: int
    ) -> tuple[DetalleSolicitud, ...]:
        al = _con_zona(al, "al")
        if not isinstance(maximo, int) or isinstance(maximo, bool) or maximo < 1:
            raise ValueError("maximo: se esperaba un entero positivo")
        return self._detalles(self._busquedas(filtro, al), al, maximo)

    def solicitud(self, numero: int, al: datetime) -> DetalleSolicitud | None:
        al = _con_zona(al, "al")
        if not isinstance(numero, int) or isinstance(numero, bool):
            raise TypeError("numero: se esperaba un entero")
        if self._busqueda is None:
            return None
        from oip.persistencia.busqueda import tablas as tablas_d

        busquedas = [
            f
            for f in self._busqueda.filas(tablas_d.client_search)
            if f["id"] == numero and f["started_at"] <= al
        ]
        detalles = self._detalles(busquedas, al, None)
        return detalles[0] if detalles else None

    def _detalles(
        self, busquedas: list[Fila], al: datetime, maximo: int | None
    ) -> tuple[DetalleSolicitud, ...]:
        if not busquedas:
            return ()
        opciones = self._opciones_de({b["id"] for b in busquedas})
        if maximo is not None and sum(len(o) for o in opciones.values()) > maximo:
            raise DemasiadasFilas
        solicitudes = self._solicitudes_de(busquedas)
        observadas = self._observadas_de(o for fs in opciones.values() for o in fs)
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

    # --- Comunes --------------------------------------------------------------------------

    def _momento(self, utc: datetime, al: datetime) -> Momento:
        return Momento.desde(utc, self._zona, al)

    def _pagina[T](self, filas: list[T], pagina: PedidoDePagina, al: datetime) -> Pagina[T]:
        inicio = 0 if pagina.despues_de is None else leer_cursor(pagina.despues_de, al)
        fin = inicio + pagina.limite
        siguiente = codificar_cursor(al, fin) if fin < len(filas) else None
        return Pagina(filas=tuple(filas[inicio:fin]), al=self._momento(al, al), siguiente=siguiente)

    def comercios(self) -> tuple[Codigo, ...]:
        return tuple(Codigo.de_comercio(c) for c in lista_de_comercios(self._config))


def _nombre(producto: Fila, oferta: Fila | None) -> str:
    """Marca y modelo si existen los dos; si no, el título de la oferta (DEC-342)."""
    if producto["brand"] and producto["model"]:
        return f"{producto['brand']} {producto['model']}"
    return oferta["title"] if oferta is not None else _SIN_NOMBRE


def _referencias(refs: Referencias | None) -> ReferenciasLeidas | None:
    """Las referencias de precio de una evaluación tal como se guardaron (sin redondear)."""
    if refs is None:
        return None
    return ReferenciasLeidas(
        precio_habitual=_monto(refs.precio_habitual),
        fuente_precio_habitual=refs.fuente_precio_habitual,
        episodio_inicio=None if refs.episodio is None else refs.episodio.inicio,
        episodio_valor_congelado=None
        if refs.episodio is None
        else _monto(refs.episodio.valor_congelado),
        precio_mercado_hoy=_monto(refs.precio_mercado_hoy),
        msrp=_monto(refs.msrp),
        minimo_60_dias_amazon=_monto(refs.minimo_60_dias_amazon),
        precio_venta_amazon=_monto(refs.precio_venta_amazon),
        valor_referencia_usados=_monto(refs.valor_referencia_usados),
    )


# --- Artículos (T47) -----------------------------------------------------------------------

_POSICION_CLASE = {clase: i for i, clase in enumerate(tablas.CLASES_IDENTIFICADOR)}
_NIVEL_ASIGNADO = Resultado.NIVEL_ASIGNADO.value
_REVISION_MANUAL = Resultado.REVISION_MANUAL.value


def tope_de_serie(hasta: datetime | None, al: datetime) -> datetime:
    """El límite superior de una serie: ``hasta``, sin pasar de ``al`` (pasarse no es error)."""
    return al if hasta is None else min(hasta, al)


def _en_rango(
    instante: datetime, desde: datetime | None, hasta: datetime | None, al: datetime
) -> bool:
    return (desde is None or instante >= desde) and instante <= tope_de_serie(hasta, al)


def _clave_observacion(fila: Fila) -> tuple[datetime, UUID]:
    return (fila["observed_at"], fila["observation_id"])


def _quedarse_con_la_ultima(ultimas: dict[UUID, Fila], fila: Fila) -> None:
    """Deja en ``ultimas`` la fila de mayor ``observed_at`` (y ``observation_id``) por
    publicación."""
    actual = ultimas.get(fila["listing_id"])
    if actual is None or _clave_observacion(fila) > _clave_observacion(actual):
        ultimas[fila["listing_id"]] = fila


def _recientes(filas: Iterable[Fila]) -> list[Fila]:
    """Capturas de la fecha más reciente a la más vieja: ``date``, ``captured_at`` y ``id``."""
    por_id = sorted(filas, key=lambda f: f["id"])
    return sorted(por_id, key=lambda f: (f["date"], f["captured_at"]), reverse=True)


def ultimo_tipo_de_cambio(puestos: Iterable[Fila]) -> Decimal | None:
    """Los pesos por dólar del último precio en pesos puesto en el tablero (TAB-35)."""
    en_pesos = [f for f in puestos if f["exchange_rate"] is not None]
    ultimo = max(en_pesos, key=lambda f: (f["recorded_at"], f["id"]), default=None)
    return None if ultimo is None else ultimo["exchange_rate"]


class _MotorArticulos:
    """La semántica de Artículos sobre filas ya leídas a ``al`` (design.md T47); la comparten
    la memoria y PostgreSQL, que solo cambian de dónde salen las filas.

    ``ultimas`` y ``disponibilidades`` traen la última fila de cada publicación (a ``al``);
    una publicación sin ellas no se ve y un producto sin publicaciones vistas tampoco.
    ``evaluaciones`` son las del motor con producto (sin rechazos) y ``vigentes``, las que son
    la vigente de su publicación; basta con que traigan la última de cada producto.
    ``de_clientes``: los productos que solo trajo la búsqueda de un cliente."""

    def __init__(
        self,
        *,
        al: datetime,
        momento: Callable[[datetime, datetime], Momento],
        productos: Mapping[UUID, Fila],
        identificadores: Iterable[Fila],
        publicaciones: Mapping[UUID, Fila],
        ultimas: Mapping[UUID, Fila],
        disponibilidades: Mapping[UUID, Fila],
        evaluaciones: Iterable[Fila],
        vigentes: Iterable[Fila],
        de_clientes: Collection[UUID] = (),
    ) -> None:
        self._de_clientes = de_clientes
        self._al = al
        self._momento = momento
        self._productos = productos
        self._publicaciones = publicaciones
        self._ultimas = ultimas
        self._disponibilidades = disponibilidades
        self._identificadores: dict[UUID, list[Fila]] = {}
        for f in identificadores:
            self._identificadores.setdefault(f["product_id"], []).append(f)
        vistas: dict[UUID, list[UUID]] = {}
        for id_publicacion in ultimas:
            publicacion = publicaciones.get(id_publicacion)
            if publicacion is not None and publicacion["product_id"] in productos:
                vistas.setdefault(publicacion["product_id"], []).append(id_publicacion)
        self._vistas = {
            id_producto: sorted(ids, key=self._orden_publicacion)
            for id_producto, ids in vistas.items()
        }
        self._evaluaciones: dict[UUID, list[Fila]] = {}
        for f in evaluaciones:
            self._evaluaciones.setdefault(f["product_id"], []).append(f)
        self._vigentes: dict[UUID, list[Fila]] = {}
        for f in vigentes:
            self._vigentes.setdefault(f["product_id"], []).append(f)

    def _orden_publicacion(self, id_publicacion: UUID) -> tuple[Any, ...]:
        publicacion = self._publicaciones[id_publicacion]
        tienda = publicacion["store_code"]
        return (publicacion["retailer_code"], tienda is None, tienda or "", id_publicacion)

    # --- Lo visible ---

    def visible(self, id_producto: UUID) -> bool:
        return id_producto in self._vistas

    def publicaciones(self, id_producto: UUID) -> list[UUID]:
        """Las publicaciones visibles del producto: comercio, sucursal (sin sucursal al final
        de su comercio) e id."""
        return self._vistas.get(id_producto, [])

    def categoria(self, id_producto: UUID) -> str | None:
        return self._productos[id_producto]["category"]

    def _ultima_observacion(self, id_producto: UUID) -> Fila:
        return max((self._ultimas[i] for i in self._vistas[id_producto]), key=_clave_observacion)

    def _ultima_evaluacion(self, id_producto: UUID) -> Fila | None:
        return max(
            self._evaluaciones.get(id_producto, ()),
            key=lambda e: (e["evaluated_at"], e["id"]),
            default=None,
        )

    def ultimas_evaluaciones(self, id_producto: UUID) -> list[UUID]:
        """Los ids de la última evaluación de cada publicación visible del producto."""
        return [
            e["id"]
            for e in (self._ultima_de(i, id_producto) for i in self._vistas[id_producto])
            if e is not None
        ]

    def _ultima_de(self, id_publicacion: UUID, id_producto: UUID) -> Fila | None:
        return max(
            (
                e
                for e in self._evaluaciones.get(id_producto, ())
                if e["listing_id"] == id_publicacion
            ),
            key=lambda e: (e["evaluated_at"], e["id"]),
            default=None,
        )

    # --- La lista ---

    def ids(self, filtro: FiltroArticulos, orden: Orden) -> list[UUID]:
        elegidos = [p for p in sorted(self._vistas) if self._cumple(p, filtro)]
        for clave, descendente in reversed(orden.claves):
            elegidos = _ordenar(elegidos, lambda p, c=clave: self._clave(c, p), descendente)
        return elegidos

    def _cumple(self, id_producto: UUID, f: FiltroArticulos) -> bool:
        if f.origen is not None and (f.origen == "clientes") != (id_producto in self._de_clientes):
            return False
        producto = self._productos[id_producto]
        if f.texto is not None:
            candidatos = [
                producto["brand"],
                producto["model"],
                *(i["value"] for i in self._identificadores.get(id_producto, ())),
            ]
            if not any(c is not None and f.texto.lower() in c.lower() for c in candidatos):
                return False
        if f.categorias and producto["category"] not in f.categorias:
            return False
        if f.comercios and not any(
            self._publicaciones[i]["retailer_code"] in f.comercios
            for i in self._vistas[id_producto]
        ):
            return False
        resultados = {v["result"] for v in self._vigentes.get(id_producto, ())}
        return (
            f.con_oportunidad is None or (_NIVEL_ASIGNADO in resultados) == f.con_oportunidad
        ) and (f.en_revision is None or (_REVISION_MANUAL in resultados) == f.en_revision)

    def _clave(self, clave: str, id_producto: UUID) -> Any:
        match clave:
            case "visto":
                return self._ultima_observacion_visto(id_producto)
            case "nombre":
                return _nombre(self._productos[id_producto], self._ultima_observacion(id_producto))
            case "descuento":
                return max(
                    (
                        v["real_discount"]
                        for v in self._vigentes.get(id_producto, ())
                        if v["real_discount"] is not None
                    ),
                    default=None,
                )
        raise AssertionError("clave de orden sin validar")  # pragma: no cover

    def _ultima_observacion_visto(self, id_producto: UUID) -> datetime:
        return max(self._ultimas[i]["observed_at"] for i in self._vistas[id_producto])

    def fila(self, id_producto: UUID) -> FilaArticulo:
        producto = self._productos[id_producto]
        ids = self._vistas[id_producto]
        publicaciones = {i: self._publicaciones[i] for i in ids}
        mas_bajo = min(
            ids,
            key=lambda i: (self._ultimas[i]["price"], publicaciones[i]["retailer_code"], i),
        )
        disponibles = [self._disponibilidades[i] for i in ids if i in self._disponibilidades]
        ultima = self._ultima_evaluacion(id_producto)
        return FilaArticulo(
            id=id_producto,
            nombre=_nombre(producto, self._ultima_observacion(id_producto)),
            categoria=_codigo(producto["category"]),
            identificadores=self._identificadores_de(id_producto),
            comercios=len({p["retailer_code"] for p in publicaciones.values()}),
            precio_mas_bajo=Monto.de(self._ultimas[mas_bajo]["price"]),
            comercio_mas_bajo=Codigo.de_comercio(publicaciones[mas_bajo]["retailer_code"]),
            disponibilidad=(
                Codigo.de(max(disponibles, key=_clave_observacion)["state"])
                if disponibles
                else None
            ),
            ultima_evaluacion=None if ultima is None else self._evaluacion(ultima),
            visto=self._momento(self._ultima_observacion_visto(id_producto), self._al),
            titulo=self._ultima_observacion(id_producto)["title"],
        )

    def _identificadores_de(self, id_producto: UUID) -> tuple[IdentificadorLeido, ...]:
        filas = sorted(
            self._identificadores.get(id_producto, ()),
            key=lambda i: (_POSICION_CLASE.get(i["kind"], len(_POSICION_CLASE)), i["value"]),
        )
        return tuple(
            IdentificadorLeido(
                Codigo(codigo=i["kind"], texto=textos.clase_de_identificador(i["kind"])),
                i["value"],
            )
            for i in filas
        )

    def _evaluacion(self, e: Fila) -> EvaluacionDeArticulo:
        return EvaluacionDeArticulo(
            id=e["id"],
            resultado=Codigo.de(e["result"]),
            nivel=_codigo(e["alert_level"]),
            canal_del_nivel=_codigo(e["alert_channel"]),
            motivo_principal=_codigo(e["main_reason"]),
            evaluada=self._momento(e["evaluated_at"], self._al),
            id_publicacion=e["listing_id"],
        )

    # --- El detalle ---

    def detalle(
        self, id_producto: UUID, referencias: Mapping[UUID, ReferenciasLeidas | None]
    ) -> DetalleArticulo:
        """``referencias`` trae las de cada evaluación de ``ultimas_evaluaciones``."""
        producto = self._productos[id_producto]
        ultima = self._ultima_observacion(id_producto)
        publicaciones = []
        for id_publicacion in self._vistas[id_producto]:
            publicacion = self._publicaciones[id_publicacion]
            observacion = self._ultimas[id_publicacion]
            evaluacion = self._ultima_de(id_publicacion, id_producto)
            publicaciones.append(
                PublicacionLeida(
                    id=id_publicacion,
                    comercio=Codigo.de_comercio(publicacion["retailer_code"]),
                    sucursal=publicacion["store_code"],
                    plataforma=publicacion["platform"],
                    recoger_en=publicacion["pickup_location"],
                    enlace=_enlace(publicacion["canonical_url"]),
                    vista_desde=self._momento(publicacion["first_seen_at"], self._al),
                    vendedor=_codigo(observacion["seller"]),
                    condicion=_codigo(observacion["condition"]),
                    precio=Monto.de(observacion["price"]),
                    antes=_monto(observacion["was_price"]),
                    liquidacion=observacion["is_clearance"],
                    envio=_monto(observacion["shipping_to_me"]),
                    disponibilidad=(
                        self._disponibilidad(self._disponibilidades[id_publicacion])
                        if id_publicacion in self._disponibilidades
                        else None
                    ),
                    observada=self._momento(observacion["observed_at"], self._al),
                    ultima_evaluacion=None if evaluacion is None else self._evaluacion(evaluacion),
                    referencias=None if evaluacion is None else referencias.get(evaluacion["id"]),
                )
            )
        evaluaciones = sorted(
            self._evaluaciones.get(id_producto, ()),
            key=lambda e: (e["evaluated_at"], e["id"]),
            reverse=True,
        )
        return DetalleArticulo(
            id=id_producto,
            nombre=_nombre(producto, ultima),
            categoria=_codigo(producto["category"]),
            contenido=producto["content"],
            identificadores=self._identificadores_de(id_producto),
            identificacion=_codigo(ultima["identification"]),
            visto=self._momento(self._ultima_observacion_visto(id_producto), self._al),
            publicaciones=tuple(publicaciones),
            evaluaciones=tuple(self._evaluacion(e) for e in evaluaciones),
            titulo=ultima["title"],
        )

    def _disponibilidad(self, f: Fila) -> DisponibilidadLeida:
        return DisponibilidadLeida(
            estado=Codigo.de(f["state"]),
            cantidad=f["quantity"],
            alcance=_codigo(f["scope"]),
            agregar_al_carrito=f["add_to_cart"],
            sucursal=f["store_code"],
            observada=self._momento(f["observed_at"], self._al),
        )

    # --- Las series (``filas`` ya están en el rango) ---

    def _series(
        self, id_producto: UUID, filas: Iterable[Fila], comercio: str | None
    ) -> Iterable[tuple[UUID, Fila, list[Fila]]]:
        por_publicacion: dict[UUID, list[Fila]] = {}
        for f in filas:
            por_publicacion.setdefault(f["listing_id"], []).append(f)
        for id_publicacion in self._vistas[id_producto]:
            publicacion = self._publicaciones[id_publicacion]
            puntos = sorted(por_publicacion.get(id_publicacion, ()), key=_clave_observacion)
            if puntos and (comercio is None or publicacion["retailer_code"] == comercio):
                yield id_publicacion, publicacion, puntos

    def series_precios(
        self, id_producto: UUID, filas: Iterable[Fila], comercio: str | None
    ) -> tuple[SeriePrecios, ...]:
        return tuple(
            SeriePrecios(
                id_publicacion=id_publicacion,
                comercio=Codigo.de_comercio(publicacion["retailer_code"]),
                sucursal=publicacion["store_code"],
                puntos=tuple(
                    PuntoPrecio(
                        id_observacion=f["observation_id"],
                        observada=self._momento(f["observed_at"], self._al),
                        precio=Monto.de(f["price"]),
                        antes=_monto(f["was_price"]),
                        liquidacion=f["is_clearance"],
                        vendedor=_codigo(f["seller"]),
                        condicion=_codigo(f["condition"]),
                    )
                    for f in puntos
                ),
            )
            for id_publicacion, publicacion, puntos in self._series(id_producto, filas, comercio)
        )

    def series_disponibilidad(
        self, id_producto: UUID, filas: Iterable[Fila], comercio: str | None
    ) -> tuple[SerieDisponibilidad, ...]:
        return tuple(
            SerieDisponibilidad(
                id_publicacion=id_publicacion,
                comercio=Codigo.de_comercio(publicacion["retailer_code"]),
                sucursal=publicacion["store_code"],
                puntos=tuple(self._disponibilidad(f) for f in puntos),
            )
            for id_publicacion, publicacion, puntos in self._series(id_producto, filas, comercio)
        )

    def puntos_amazon(self, filas: Iterable[Fila]) -> tuple[PuntoAmazon, ...]:
        return tuple(
            PuntoAmazon(
                id_observacion=f["observation_id"],
                id_publicacion=f["listing_id"],
                observada=self._momento(f["observed_at"], self._al),
                precio_buy_box=_monto(f["buy_box_price"]),
                vendedores_nuevos=f["sellers_new"],
                ranking_principal=f["rank_main"],
                ranking_secundario=f["rank_sub"],
                resenas=f["reviews"],
                comprados_ultimo_mes=f["bought_last_month"],
            )
            for f in sorted(filas, key=_clave_observacion)
        )

    # --- Las capturas ---

    def capturas(
        self,
        comparables: Iterable[Fila],
        estimados: Iterable[Fila],
        msrp: Iterable[Fila],
        demandas: Iterable[Fila],
        puestos: Iterable[Fila] = (),
        tipo_de_cambio: Decimal | None = None,
    ) -> CapturasArticulo:
        """Las capturas del producto a ``al`` (``demandas``: las de su categoría; ``puestos``: sus
        renglones de TAB-35)."""
        al = self._al
        puestos = tuple(puestos)
        del_tablero = {f["id"] for f in puestos}
        por_recalcular = min(
            (f["removed_at"] or f["recorded_at"] for f in puestos if f["recalculated_at"] is None),
            default=None,
        )
        demanda = max(demandas, key=lambda f: (f["date"], f["captured_at"], f["id"]), default=None)
        return CapturasArticulo(
            comparables=tuple(
                ComparableLeido(
                    id=f["id"],
                    condicion=Codigo.de(f["condition"]),
                    precio_pedido=Monto.de(f["asking_price"]),
                    moneda=f["currency"],
                    tipo_de_cambio=f["exchange_rate"],
                    precio_usd=Monto.de(f["price_usd"]),
                    ciudad=f["city"],
                    fecha=f["date"],
                    vendido=f["sold"],
                    capturada=self._momento(f["captured_at"], al),
                    del_tablero=f["id"] in del_tablero,
                )
                for f in _recientes(comparables)
            ),
            estimados=tuple(
                EstimadoLeido(
                    id=f["id"],
                    condicion=_codigo(f["condition"]),
                    precio=Monto.de(f["price"]),
                    fecha=f["date"],
                    capturada=self._momento(f["captured_at"], al),
                    del_tablero=f["id"] in del_tablero,
                )
                for f in _recientes(estimados)
            ),
            msrp=tuple(
                MsrpLeido(
                    id=f["id"],
                    valor=Monto.de(f["value"]),
                    fuente=f["source"],
                    fecha=f["date"],
                    capturada=self._momento(f["captured_at"], al),
                )
                for f in _recientes(msrp)
            ),
            demanda_local=(
                None
                if demanda is None
                else DemandaLeida(
                    categoria=Codigo.de(demanda["category"]),
                    nivel=Codigo.de(demanda["level"]),
                    fecha=demanda["date"],
                    capturada=self._momento(demanda["captured_at"], al),
                )
            ),
            por_recalcular=(None if por_recalcular is None else self._momento(por_recalcular, al)),
            ultimo_tipo_de_cambio=tipo_de_cambio,
        )
