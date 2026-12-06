"""``ConsultasLecturaMemoria`` (CMP-33): el puerto de lectura sobre un ``RepositorioMemoria``.

Misma semántica que el adaptador de PostgreSQL (la comprueba la batería de contrato
``tests/test_lectura_contrato.py``): solo lee, nada posterior a ``al`` entra, la vigente sale
de ``vigentes_en_memoria`` (CMP-25) y no decide nada. Lee las filas con
``RepositorioMemoria.filas``. Sin reloj, sin red.
"""

import json
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, tzinfo
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID
from zoneinfo import ZoneInfo

from oip.catalogos import Canal, EstadoCanal, Motivo, Nivel, Resultado
from oip.configuracion import ConfiguracionVersionada
from oip.evaluacion.contexto import RegistroEvaluacion
from oip.lectura import textos
from oip.lectura.filtros import (
    CLAVES_EVALUACIONES,
    CLAVES_REVISION,
    FiltroCargas,
    FiltroEvaluaciones,
    FiltroRevision,
    Orden,
    codificar_cursor,
    leer_cursor,
    lista_de_comercios,
)
from oip.lectura.filtros import Pagina as PedidoDePagina
from oip.lectura.formato import Codigo, Momento, Monto, Porcentaje
from oip.lectura.modelos import (
    CanalLeido,
    DetalleCarga,
    DetalleEvaluacion,
    EvaluacionDeCarga,
    FilaCarga,
    FilaEvaluacion,
    FilaRechazo,
    FilaRevision,
    ObservacionUsadaLeida,
    Pagina,
    ReferenciasLeidas,
    Resumen,
    VersionConfiguracionLeida,
)
from oip.lectura.puerto import DemasiadasFilas
from oip.persistencia import tablas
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
    (nombre IANA o ``tzinfo``) para el texto de las fechas."""

    def __init__(
        self, repo: RepositorioMemoria, config: ConfiguracionVersionada, zona: str | tzinfo
    ) -> None:
        if not isinstance(repo, RepositorioMemoria):
            raise TypeError("repo: se esperaba un RepositorioMemoria")
        self._repo = repo
        self._config = config
        self._zona = ZoneInfo(zona) if isinstance(zona, str) else zona

    def __repr__(self) -> str:
        return "ConsultasLecturaMemoria()"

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
        abiertas = vigentes_en_memoria(
            vista.evaluaciones, vista.observaciones, al, resultados={Resultado.NIVEL_ASIGNADO}
        )
        ultimo = max((o["observed_at"] for o in vista.ofertas.values()), default=None)
        return Resumen(
            cargados=sum(c["loaded"] for c in cargas),
            rechazados=sum(c["rejected"] for c in cargas),
            evaluadas=len(evaluadas),
            abiertas=len(abiertas),
            ultimo_dato=None if ultimo is None else self._momento(ultimo, al),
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
            vigentes = set(
                vigentes_en_memoria(
                    vista.evaluaciones,
                    vista.observaciones,
                    al,
                    resultados=[Resultado(r) for r in filtro.resultados] or None,
                )
            )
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
        return [self._fila_evaluacion(e, vista) for e in elegidas]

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
        vigentes = set(
            vigentes_en_memoria(
                vista.evaluaciones,
                vista.observaciones,
                al,
                resultados={Resultado.REVISION_MANUAL},
            )
        )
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
            referencias=None
            if refs is None
            else ReferenciasLeidas(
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
            ),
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
            or elegido["net_margin"] is None
        ):
            return None
        return textos.en_una_frase(
            habitual=Monto.de(refs.precio_habitual).texto,
            hoy=Monto.de(oferta["price"]).texto,
            descuento=Porcentaje.de(r.descuento_real).texto,
            canal=Codigo.de(r.canal_elegido).texto,
            venta=Monto.de(elegido["sale_price"]).texto,
            margen=Monto.de(elegido["net_margin"]).texto,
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
