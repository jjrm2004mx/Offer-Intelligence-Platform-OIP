"""T73 (73.2): servicio de la búsqueda por artículo (CMP-75; design.md §1 y §4; D7, D8).

Todo en memoria y sintético: la solicitud y las observaciones entran por el cargador de la parte
B (como un archivo) y lo del Worker por ``RecepcionIngesta`` (como ``POST /v1/resultados``), con
comercios de prueba de dominio example.com y un reloj falso. Ningún comercio se consulta y
ninguna prueba abre la red (DEC-194).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import logging
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

import test_t06_tester as t06
import test_t22_tester as t22
from config_tienda_prueba import (
    DOMINIO_PRUEBA,
    DOMINIO_PRUEBA_2,
    TIENDA_PRUEBA,
    TIENDA_PRUEBA_2,
)
from config_v4 import configuracion_v4
from oip import cli
from oip.adquisicion import EstadoTrabajo, TipoTrabajo, Trabajo, elegir
from oip.adquisicion.pausas import Pausa
from oip.adquisicion.planificador import Catalogo, planificar
from oip.adquisicion.servicio import ServicioAdquisicion
from oip.avisos.mensajes import (
    AvisoBusquedaLista,
    RecomendadaBusqueda,
    mensaje_busqueda_lista,
    mensaje_busqueda_tarde,
)
from oip.busqueda.modelos import EstadoComercio, Resultado, item_de
from oip.busqueda.servicio import ServicioBusqueda, estado_al_armar, planear, tiendas_de
from oip.catalogos import EstadoDisponibilidad
from oip.entradas.cargador import cargar
from oip.entradas.contrato import leer_observacion
from oip.ingesta.recepcion import RecepcionIngesta
from oip.persistencia.adquisicion import (
    RepositorioAdquisicionMemoria,
    RepositorioAdquisicionPostgres,
)
from oip.persistencia.busqueda import (
    ALIAS_OCULTO,
    EstadoBusqueda,
    RepositorioBusquedaMemoria,
    RepositorioBusquedaPostgres,
    TipoAvisoBusqueda,
)
from oip.persistencia.repositorios import RepositorioMemoria, RepositorioPostgres, crear_motor

TIJUANA = ZoneInfo("America/Tijuana")
#: Miércoles 16 de diciembre, 10:00 en Tijuana: dentro del horario de la fase 1.
T = dt.datetime(2026, 12, 16, 10, 0, tzinfo=TIJUANA)
MIN = dt.timedelta(minutes=1)
EQUIPO = "PC-JESUS"
HOY = dt.date(2026, 12, 1)
GTIN = t22.GTIN_TALADRO
MODELO = "TD-T73-1"
ALIAS = "cliente-centinela-t73"  # nunca debe salir del Core
TP, TP2 = TIENDA_PRUEBA, TIENDA_PRUEBA_2


def _config(**cambios: Any):
    base = {
        "acquisition__phase": 1,
        "acquisition__authorized_host": EQUIPO,
        f"retailers__{TP}__active": True,
        f"retailers__{TP}__terms_reviewed_on": HOY,
        f"retailers__{TP2}__active": True,
        f"retailers__{TP2}__terms_reviewed_on": HOY,
    }
    return configuracion_v4(**{**base, **cambios})


class Ids:
    def __init__(self, base: int = 0x7300_0000) -> None:
        self.n = base

    def __call__(self) -> UUID:
        self.n += 1
        return UUID(int=self.n)


class Entorno:
    """Las partes B, A y D en memoria sobre la misma base, con la configuración "4" en TAB-01."""

    def __init__(self, config=None, *, version=None, motor=None) -> None:
        self.config = _config() if config is None else config
        self.motor = motor
        if motor is None:
            self.base = RepositorioMemoria()
            self.adq = RepositorioAdquisicionMemoria(self.base)
            self.repo = RepositorioBusquedaMemoria(self.adq)
        else:
            self.base = RepositorioPostgres(motor)
            self.adq = RepositorioAdquisicionPostgres(motor)
            self.repo = RepositorioBusquedaPostgres(motor)
        self.version, _ = self.base.guardar_version_configuracion(
            self.config if version is None else version,
            cargada_en=dt.datetime(2026, 1, 1, tzinfo=dt.UTC),
        )
        self.ids = Ids()
        cfg = self.config
        self.servicio = ServicioBusqueda(self.repo, self.adq, self.base, cfg, nuevo_id=self.ids)
        self.adquisicion = ServicioAdquisicion(self.adq, cfg, nuevo_id=self.ids)
        self.recepcion = RecepcionIngesta(
            self.adquisicion, self.adq, self.base, cfg.contenido, nuevo_id=self.ids
        )
        self.n = 0

    def cargar(self, *registros: dict[str, Any], instante: dt.datetime = T):
        contenido = "\n".join(json.dumps(r) for r in registros).encode("utf-8")
        self.n += 1
        return cargar(
            f"t73-{self.n}.jsonl", contenido, self.base, self.version, instante, nuevo_id=self.ids
        )

    def solicitud(self, *, instante: dt.datetime = T, **cambios: Any):
        datos = {
            "recordType": "client_request",
            "clientAlias": ALIAS,
            "items": [GTIN],
            "quantity": 1,
            "modality": "link_only",
            "date": "2026-12-16",
            **cambios,
        }
        reporte = self.cargar(datos, instante=instante)
        assert reporte.cargados == 1, reporte.a_json()
        return reporte

    def entregar(
        self,
        trabajo: Trabajo,
        observaciones=(),
        *,
        ahora: dt.datetime,
        outcome="OK",
        error="SIN_EXTRACTOR",
    ):
        """El Worker toma ``trabajo`` y entrega su resultado por ``oip-ingesta``."""
        assert self.adquisicion.latido(1, EQUIPO, ahora)
        tomado = self.adquisicion.tomar(ahora, comercio=trabajo.comercio)
        assert tomado is not None and tomado.id == trabajo.id
        cuerpo = {
            "crawlJobId": trabajo.id,
            "outcome": outcome,
            "durationMs": 1200,
            "accessMode": "browser",
            "errorCode": None if outcome == "OK" else error,
            "observations": list(observaciones),
            "candidates": [],
        }
        return self.recepcion.resultados(json.dumps(cuerpo).encode("utf-8"), ahora)


def _obs(comercio: str, precio: str, extraido: dt.datetime, *, n: int = 1, **cambios: Any):
    """Observación en línea de un comercio de prueba (contrato 3.1)."""
    dominio = f"www.{DOMINIO_PRUEBA}" if comercio == TP else DOMINIO_PRUEBA_2
    producto = {"title": "Taladro sintetico T73", "brand": "MarcaT73", "model": MODELO}
    return t22._obs(
        comercio,
        f"https://{dominio}/p/T73-{comercio}-{n}",
        precio,
        extraido.isoformat(),
        producto,
        GTIN,
        availability={"state": "in_stock_confirmed", "addToCart": True},
        idempotencyKey=f"t73-{comercio}-{n}-{extraido.isoformat()}",
        **cambios,
    )


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def e(request):
    """El entorno en memoria y, con ``OIP_TEST_DATABASE_URL``, sobre PostgreSQL (la misma
    batería prueba los dos repositorios de la parte D, 73.1)."""
    if request.param == "memoria":
        yield Entorno()
        return
    motor = crear_motor(t06._url())
    t06._limpiar(motor)
    try:
        t06._alembic(motor, "upgrade", "head")
        yield Entorno(motor=motor)
    finally:
        t06._limpiar(motor)
        motor.dispose()


# --- Disparo -----------------------------------------------------------------------------------


@pytest.mark.scenario("D8")
def test_cargar_una_solicitud_crea_una_busqueda_buscando_que_pide_sus_datos(e):
    e.solicitud()
    r = e.servicio.tick(T + MIN)
    assert r.creadas == (1,) and r.planeadas == (1,) and r.pedidos == 2
    b = e.repo.leer(1)
    assert b.estado is EstadoBusqueda.BUSCANDO
    assert b.iniciada_en == T.astimezone(dt.UTC)  # el fin de la carga
    assert b.items == (GTIN,)
    assert b.comercios[TP] is EstadoComercio.PENDIENTE
    assert b.comercios[TP2] is EstadoComercio.PENDIENTE
    assert b.comercios["walmart"] is EstadoComercio.SIN_ADQUISICION  # active: false
    trabajos = e.repo.trabajos(1)
    assert {t.comercio for t in trabajos} == {TP, TP2}
    for t in trabajos:
        assert t.tipo is TipoTrabajo.REQUEST and t.prioridad == 40
        assert t.busqueda == 1 and t.consulta == GTIN and t.objetivo == GTIN
        assert t.estado is EstadoTrabajo.PENDIENTE and t.sucursal is None
    # La vuelta siguiente no crea otra búsqueda ni otros trabajos.
    r = e.servicio.tick(T + 2 * MIN)
    assert r.creadas == () and r.pedidos == 0 and len(e.repo.listar()) == 1


def test_una_solicitud_cargada_con_la_configuracion_3_no_se_busca():
    from config_v3 import configuracion_v3

    e = Entorno(version=configuracion_v3())
    e.solicitud()
    assert e.servicio.tick(T + MIN).creadas == ()
    assert e.repo.listar() == ()


def test_oip_solicitud_buscar_crea_otra_busqueda_de_la_misma_solicitud(e):
    e.solicitud()
    e.servicio.tick(T + MIN)
    solicitud = e.repo.listar()[0].solicitud
    numero = e.servicio.buscar(solicitud, T + 90 * MIN)
    assert numero == 2
    nueva = e.repo.leer(2)
    assert nueva.solicitud == solicitud and nueva.estado is EstadoBusqueda.BUSCANDO
    assert nueva.iniciada_en == (T + 90 * MIN).astimezone(dt.UTC)
    assert e.servicio.buscar(UUID(int=99), T) is None


def test_el_repositorio_entrega_la_solicitud_sin_el_alias(e):
    e.solicitud()
    (guardada,) = e.repo.solicitudes_sin_busqueda()
    assert guardada.solicitud.client_alias == ALIAS_OCULTO
    assert ALIAS not in repr(guardada)


# --- Caché de 1 h --------------------------------------------------------------------------


@pytest.mark.parametrize(("minutos", "pide"), [(59, False), (61, True)])
def test_una_observacion_de_59_min_se_reutiliza_y_una_de_61_pide_un_request(e, minutos, pide):
    e.cargar(_obs(TP, "49.00", T - minutos * MIN), instante=T - minutos * MIN)
    e.solicitud()
    e.servicio.tick(T)
    comercios = {t.comercio for t in e.repo.trabajos(1)}
    assert (TP in comercios) is pide
    assert TP2 in comercios  # de la otra cadena no hay dato


def test_la_cache_pide_cada_tienda_elegida_y_en_linea():
    cfg = _config(
        stores__zz1={"retailer": TP, "garita_km": 5},
        stores__zz2={"retailer": TP, "garita_km": 60},  # LEJOS: no se elige
    )
    contenido = cfg.contenido
    assert tiendas_de(TP, contenido) == ("zz1",)
    solicitud = Entorno(cfg).config  # solo para leer la configuración
    del solicitud
    en_linea = leer_observacion(_obs(TP, "49.00", T - 10 * MIN))
    en_tienda = leer_observacion(
        _obs(TP, "45.00", T - 10 * MIN, n=2, storeCode="zz1", purchaseMode="tienda")
    )
    sol = _solicitud_de()
    plan = planear(sol, {}, {}, {}, [en_linea], T, contenido)
    assert (TP, item_de(GTIN)) in plan.pedidos  # falta la tienda zz1
    plan = planear(sol, {}, {}, {}, [en_linea, en_tienda], T, contenido)
    assert (TP, item_de(GTIN)) not in plan.pedidos
    assert plan.comercios[TP] is EstadoComercio.CONSULTADO


def _solicitud_de(**cambios: Any):
    from oip.entradas.capturas import leer_captura

    datos = {
        "clientAlias": ALIAS,
        "items": [GTIN],
        "quantity": 1,
        "modality": "link_only",
        "date": "2026-12-16",
        **cambios,
    }
    return leer_captura("client_request", datos, zona="America/Tijuana")


# --- D7 y estados de los comercios -------------------------------------------------------------


@pytest.mark.scenario("D7")
def test_d7_walmart_en_pausa_no_se_consulta_y_el_request_de_target_pasa_antes_que_el_track():
    cfg = _config(
        retailers__walmart__active=True,
        retailers__walmart__terms_reviewed_on=HOY,
        retailers__target__active=True,
        retailers__target__terms_reviewed_on=HOY,
    ).contenido
    pausa = Pausa("walmart", T - 30 * MIN, None, 1, 3, 10)
    plan = planear(_solicitud_de(), {"walmart": (pausa,)}, {}, {}, [], T, cfg)
    assert plan.comercios["walmart"] is EstadoComercio.EN_PAUSA
    assert EstadoComercio.EN_PAUSA.texto == "no consultado (en pausa)"
    assert plan.comercios["target"] is EstadoComercio.PENDIENTE
    assert ("walmart", item_de(GTIN)) not in plan.pedidos
    assert ("target", item_de(GTIN)) in plan.pedidos

    # La búsqueda automatizada recorre Target: su TRACK espera desde antes que el REQUEST.
    track = Trabajo(
        "a", "target", TipoTrabajo.TRACK, "https://x/1", EstadoTrabajo.PENDIENTE, T - 9 * MIN
    )
    pedido = Trabajo(
        "b",
        "target",
        TipoTrabajo.REQUEST,
        GTIN,
        EstadoTrabajo.PENDIENTE,
        T,
        busqueda=1,
        consulta=GTIN,
    )
    pausas = {"walmart": (pausa,)}
    assert elegir([track, pedido], pausas, {}, T, cfg) is pedido
    # Con los mismos límites: fuera de horario de la fase 1 tampoco sale el del cliente.
    noche = dt.datetime(2026, 12, 16, 23, 0, tzinfo=TIJUANA)
    assert elegir([track, pedido], pausas, {}, noche, cfg) is None
    # Y con el tope diario de la fase 1 alcanzado, tampoco.
    tope = cfg.acquisition.phase1.daily_cap
    assert elegir([track, pedido], pausas, {"target": tope}, T, cfg) is None


def test_comercio_inactivo_o_ficha_de_amazon_sale_sin_adquisicion():
    cfg = _config(retailers__amazon__active=True, retailers__amazon__terms_reviewed_on=HOY)
    plan = planear(_solicitud_de(), {}, {}, {}, [], T, cfg.contenido)
    assert plan.comercios["amazon"] is EstadoComercio.SIN_ADQUISICION  # sin fuente hasta T75
    assert plan.comercios["bestbuy"] is EstadoComercio.SIN_ADQUISICION  # active: false
    assert EstadoComercio.SIN_ADQUISICION.texto == "no consultado (sin adquisición)"
    assert all(c in (TP, TP2) for c, _ in plan.pedidos)


def test_tope_de_la_fase_1_agotado_sale_tope_diario():
    cfg = _config().contenido
    tope = cfg.acquisition.phase1.daily_cap
    plan = planear(_solicitud_de(), {}, {TP: tope}, {}, [], T, cfg)
    assert plan.comercios[TP] is EstadoComercio.TOPE_DIARIO
    assert EstadoComercio.TOPE_DIARIO.texto == "no consultado (tope diario)"
    assert (TP, item_de(GTIN)) not in plan.pedidos
    plan = planear(_solicitud_de(), {}, {TP: tope - 1}, {}, [], T, cfg)
    assert plan.comercios[TP] is EstadoComercio.PENDIENTE


def _config_serpapi(**cambios: Any):
    return _config(
        **{
            "acquisition__tracking__sources": {
                "homedepot": {"via": "serpapi", "daily_cap": 8, "store_codes": ["1034"]}
            },
            "retailers__homedepot__active": True,
            "retailers__homedepot__terms_reviewed_on": HOY,
            "retailers__homedepot__access_mode": "api",
            **cambios,
        }
    ).contenido


def test_home_depot_por_serpapi_comparte_el_tope_de_8_con_el_seguimiento():
    cfg = _config_serpapi()
    dos = _solicitud_de(items=[GTIN, MODELO])
    # El GTIN gasta 2 búsquedas (buscador y ficha) y el modelo 1 (T75).
    plan = planear(dos, {}, {}, {"homedepot": 5}, [], T, cfg)
    assert plan.comercios["homedepot"] is EstadoComercio.PENDIENTE
    assert [c for c, _ in plan.pedidos].count("homedepot") == 2
    # 6 de hoy + 3 > 8: no se pide la mitad, sale "tope diario".
    plan = planear(dos, {}, {}, {"homedepot": 6}, [], T, cfg)
    assert plan.comercios["homedepot"] is EstadoComercio.TOPE_DIARIO
    # Fuera del horario de la fase 1 SerpApi sí se planea (no sale de la IP de casa).
    noche = dt.datetime(2026, 12, 16, 23, 0, tzinfo=TIJUANA)
    assert (
        planear(dos, {}, {}, {}, [], noche, cfg).comercios["homedepot"] is EstadoComercio.PENDIENTE
    )


def test_si_el_worker_ya_no_tiene_consultas_no_se_le_pide_aunque_la_cuenta_alcance():
    cfg = _config_serpapi()
    pedido = _solicitud_de(items=[MODELO])
    plan = planear(pedido, {}, {}, {}, [], T, cfg, agotados={"homedepot"})
    assert plan.comercios["homedepot"] is EstadoComercio.TOPE_DIARIO
    assert "homedepot" not in [c for c, _ in plan.pedidos]


def test_el_planificador_de_a_cuenta_los_request_de_hoy_en_el_tope_de_serpapi():
    cfg = _config_serpapi()
    pedidos = [
        Trabajo(
            f"r{i}",
            "homedepot",
            TipoTrabajo.REQUEST,
            GTIN,
            EstadoTrabajo.HECHO,
            T,
            busqueda=1,
            consulta=GTIN,
        )
        for i in range(8)
    ]
    from decimal import Decimal

    from oip.adquisicion.planificador import DescubiertoPendiente

    catalogo = Catalogo(
        descubiertos=(
            DescubiertoPendiente(
                "homedepot", "https://www.homedepot.com/p/1", "tools", Decimal(50)
            ),
        )
    )

    def seguimientos(trabajos):
        nuevos = planificar(catalogo, trabajos, {}, T, cfg, consultas_hoy={})
        return [n for n in nuevos if n.tipo is TipoTrabajo.TRACK]

    assert seguimientos(pedidos[:4]) == []  # 4 GTIN = 8 búsquedas (T75)
    assert len(seguimientos(pedidos[:3])) == 1


def test_estado_al_armar_de_un_comercio_consultado():
    plan = {
        TP: EstadoComercio.PENDIENTE,
        TP2: EstadoComercio.PENDIENTE,
        "walmart": EstadoComercio.EN_PAUSA,
    }
    abierto = Trabajo(
        "1", TP, TipoTrabajo.REQUEST, GTIN, EstadoTrabajo.REINTENTO, T, busqueda=1, consulta=GTIN
    )
    fallido = dataclasses.replace(abierto, id="2", comercio=TP2, estado=EstadoTrabajo.FALLIDO)
    estados = estado_al_armar(plan, [abierto, fallido])
    assert estados == {
        TP: EstadoComercio.PENDIENTE,
        TP2: EstadoComercio.ERROR_CONSULTA,
        "walmart": EstadoComercio.EN_PAUSA,
    }
    hecho = dataclasses.replace(abierto, estado=EstadoTrabajo.HECHO)
    assert estado_al_armar(plan, [hecho, fallido])[TP] is EstadoComercio.CONSULTADO


# --- Cierre, D8 y avisos -----------------------------------------------------------------------


@pytest.mark.scenario("D8")
def test_d8_a_sin_observaciones_en_ningun_comercio_sin_resultados_revisar_el_modelo(e):
    e.solicitud()
    e.servicio.tick(T)
    for t in e.repo.trabajos(1):
        e.entregar(t, ahora=T + 5 * MIN)
    r = e.servicio.tick(T + 6 * MIN)
    assert r.listas == (1,)
    b = e.repo.leer(1)
    assert b.estado is EstadoBusqueda.LISTA and b.resultado is Resultado.SIN_RESULTADOS
    assert b.resultado.texto == "sin resultados, revisar el modelo"
    assert b.comercios[TP] is EstadoComercio.CONSULTADO
    (aviso,) = e.repo.avisos_pendientes()
    assert aviso.tipo is TipoAvisoBusqueda.LISTA and aviso.recomendada is None


@pytest.mark.scenario("D8")
def test_d8_b_a_los_60_min_parcial_y_un_aviso_y_al_llegar_lo_que_falta_lista(e):
    e.solicitud()
    e.servicio.tick(T)
    trabajos = {t.comercio: t for t in e.repo.trabajos(1)}
    # Llega lo de tienda-prueba-2; tienda-prueba sigue sin responder.
    e.entregar(trabajos[TP2], [_obs(TP2, "52.00", T + 9 * MIN)], ahora=T + 10 * MIN)
    assert e.servicio.tick(T + 59 * MIN).parciales == ()
    assert e.repo.leer(1).estado is EstadoBusqueda.BUSCANDO

    r = e.servicio.tick(T + 60 * MIN)
    assert r.parciales == (1,)
    b = e.repo.leer(1)
    assert b.estado is EstadoBusqueda.PARCIAL and b.comercios[TP] is EstadoComercio.PENDIENTE
    assert b.resultado is Resultado.CON_OPCIONES
    recomendada = next(o for o in e.repo.opciones(1) if o.recomendada)
    assert recomendada.comercio == TP2 and recomendada.total == t22.Decimal("52.00")
    (aviso,) = e.repo.avisos_pendientes()
    assert aviso.tipo is TipoAvisoBusqueda.TARDE
    assert e.repo.marcar_aviso(1, TipoAvisoBusqueda.TARDE, T + 61 * MIN)
    assert not e.repo.marcar_aviso(1, TipoAvisoBusqueda.TARDE, T + 62 * MIN)  # no se repite
    assert e.repo.avisos_pendientes() == ()
    assert e.servicio.tick(T + 70 * MIN).parciales == ()  # sigue parcial sin otro aviso

    # Llega lo que faltaba: se vuelve a armar y pasa a LISTA con la nueva recomendada.
    e.entregar(trabajos[TP], [_obs(TP, "49.00", T + 74 * MIN)], ahora=T + 75 * MIN)
    assert e.servicio.tick(T + 76 * MIN).listas == (1,)
    b = e.repo.leer(1)
    assert b.estado is EstadoBusqueda.LISTA and b.comercios[TP] is EstadoComercio.CONSULTADO
    opciones = e.repo.opciones(1)
    recomendada = next(o for o in opciones if o.recomendada)
    assert recomendada.comercio == TP and recomendada.ahorro == t22.Decimal("3.00")
    assert [o.comercio for o in opciones] == [TP, TP2]
    (aviso,) = e.repo.avisos_pendientes()
    assert aviso.tipo is TipoAvisoBusqueda.LISTA and aviso.recomendada == recomendada


def test_un_request_fallido_deja_el_comercio_sin_resultado_por_error(e):
    e.solicitud()
    e.servicio.tick(T)
    trabajos = {t.comercio: t for t in e.repo.trabajos(1)}
    e.entregar(trabajos[TP], outcome="ERROR", ahora=T + 5 * MIN)
    e.entregar(trabajos[TP2], [_obs(TP2, "52.00", T + 5 * MIN)], ahora=T + 6 * MIN)
    e.servicio.tick(T + 7 * MIN)
    b = e.repo.leer(1)
    assert b.estado is EstadoBusqueda.LISTA
    assert b.comercios[TP] is EstadoComercio.ERROR_CONSULTA
    assert EstadoComercio.ERROR_CONSULTA.texto == "sin resultado (error de consulta)"


def test_reservado_a_clientes_no_cierra_las_busquedas_del_dia(e):
    # El seguimiento se quedó sin cupo, pero las de clientes siguen ahí (DEC-376).
    e.solicitud()
    e.servicio.tick(T)
    trabajos = {t.comercio: t for t in e.repo.trabajos(1)}
    e.entregar(trabajos[TP], outcome="ERROR", error="RESERVADO_CLIENTES", ahora=T + MIN)
    assert e.adq.sin_presupuesto(T, T + 2 * MIN) == frozenset()


def test_sin_presupuesto_en_el_worker_sale_tope_diario_y_no_error(e):
    e.solicitud()
    e.servicio.tick(T)
    trabajos = {t.comercio: t for t in e.repo.trabajos(1)}
    ya = T + 5 * MIN
    e.entregar(trabajos[TP], outcome="ERROR", error="PRESUPUESTO_AGOTADO", ahora=ya)
    e.entregar(trabajos[TP2], outcome="ERROR", ahora=ya)
    e.servicio.tick(T + 7 * MIN)
    b = e.repo.leer(1)
    assert b.estado is EstadoBusqueda.LISTA
    assert b.comercios[TP] is EstadoComercio.TOPE_DIARIO
    assert b.comercios[TP2] is EstadoComercio.ERROR_CONSULTA
    # Solo lo que cae entre los dos instantes, los dos incluidos.
    dicho = {(TP, trabajos[TP].id)}
    assert e.adq.sin_presupuesto(ya, ya) == dicho
    assert e.adq.sin_presupuesto(T, ya - MIN) == e.adq.sin_presupuesto(ya + MIN, ya + 2 * MIN)
    assert e.adq.sin_presupuesto(ya + MIN, ya + 2 * MIN) == frozenset()


def test_con_todo_en_cache_la_busqueda_queda_lista_en_la_misma_vuelta(e):
    e.cargar(_obs(TP, "49.00", T - 5 * MIN), _obs(TP2, "52.00", T - 5 * MIN), instante=T - 5 * MIN)
    e.solicitud()
    r = e.servicio.tick(T + MIN)
    assert r.planeadas == (1,) and r.listas == (1,) and r.pedidos == 0
    assert e.repo.trabajos(1) == ()
    assert next(o for o in e.repo.opciones(1) if o.recomendada).comercio == TP


# --- Mensajes y oip-avisos ---------------------------------------------------------------------


def test_mensajes_de_la_busqueda_sin_alias_ni_url_del_comercio():
    lista = AvisoBusquedaLista(
        7,
        (GTIN,),
        RecomendadaBusqueda(
            TP,
            "tp-cv",
            t22.Decimal("49.00"),
            EstadoDisponibilidad.IN_STOCK_CONFIRMED,
            ahorro=t22.Decimal("3.00"),
            viaje=t22.Decimal("55.00"),
            entrega=t22.Decimal("9.50"),
        ),
    )
    texto = mensaje_busqueda_lista(lista, url_tablero="https://oip.example.org")
    assert texto.startswith("🔎 <b>Búsqueda 7 lista</b>")
    assert "$64.50" in texto and "$3.00" in texto
    assert 'href="https://oip.example.org/solicitudes/7"' in texto
    assert "example.com" not in texto and ALIAS not in texto
    sin = AvisoBusquedaLista(8, (MODELO,), None, "sin opciones disponibles")
    texto = mensaje_busqueda_lista(sin, url_tablero="https://oip.example.org", desarrollo=True)
    assert "Sin opciones disponibles" in texto and "Repetir la búsqueda más tarde" in texto
    assert texto.startswith("🧪")
    tarde = mensaje_busqueda_tarde(9, [TP], url_tablero="https://oip.example.org")
    assert tarde.startswith("🛑 <b>Búsqueda 9 sin terminar a la hora</b>")
    assert TP in tarde


def test_oip_avisos_manda_el_aviso_una_vez_y_marca_la_busqueda(e, caplog):
    from oip.avisos.servicio import Servicio
    from oip.avisos.telegram import EmisorFalso
    from oip.persistencia.avisos import RepositorioAvisosMemoria, RepositorioAvisosPostgres
    from oip.viajes.reconsulta import ReConsultaSinParteA

    caplog.set_level(logging.DEBUG)
    e.solicitud()
    e.servicio.tick(T)
    for t in e.repo.trabajos(1):
        e.entregar(t, ahora=T + 5 * MIN)
    e.servicio.tick(T + 6 * MIN)
    emisor = EmisorFalso([True] * 10)
    servicio = Servicio(
        e.base,
        RepositorioAvisosMemoria(e.base) if e.motor is None else RepositorioAvisosPostgres(e.motor),
        e.config,
        emisor,
        ReConsultaSinParteA(),
        "America/Tijuana",
        url_tablero="https://oip.ejemplo.test",
        busquedas=e.repo,
    )
    servicio.tick(T + 7 * MIN)
    servicio.tick(T + 8 * MIN)
    textos = [h for h, _ in emisor.enviados]
    enviados = [m for m in textos if "Búsqueda 1" in m]
    assert len(enviados) == 1 and enviados[0].startswith("🔎")
    assert e.repo.leer(1).avisada_lista_en == (T + 7 * MIN).astimezone(dt.UTC)
    assert ALIAS not in "".join(textos) and ALIAS not in caplog.text


# --- oip-ingesta y CLI ---------------------------------------------------------------------


def test_la_vuelta_de_ingesta_corre_la_busqueda_antes_y_una_falla_no_detiene_a_la_otra():
    orden: list[str] = []

    def falla(_):
        orden.append("busqueda")
        raise RuntimeError("x")

    vuelta = cli._tick_de_ingesta(lambda _: orden.append("adquisicion"), falla)
    with pytest.raises(RuntimeError):
        vuelta(T)
    assert orden == ["busqueda", "adquisicion"]
    orden.clear()
    cli._tick_de_ingesta(lambda _: orden.append("adquisicion"), None)(T)
    assert orden == ["adquisicion"]


def test_cli_solicitud_buscar_y_estado(e, tmp_path):
    import io

    e.solicitud()
    e.servicio.tick(T)
    ruta = tmp_path / "config.yaml"
    ruta.write_text(_texto_config(), encoding="utf-8")
    salida, errores = io.StringIO(), io.StringIO()
    solicitud = e.repo.leer(1).solicitud
    codigo = cli.main(
        ["solicitud", "buscar", str(solicitud)],
        entorno={"OIP_CONFIG": str(ruta)},
        salida=salida,
        errores=errores,
        reloj=lambda: T + 2 * MIN,
        repositorio_busqueda=lambda *_: e.repo,
    )
    assert codigo == 0, errores.getvalue()
    assert json.loads(salida.getvalue()) == {"number": 2, "state": "BUSCANDO"}
    salida = io.StringIO()
    codigo = cli.main(
        ["solicitud", "estado", "1"],
        entorno={"OIP_CONFIG": str(ruta)},
        salida=salida,
        errores=errores,
        repositorio_busqueda=lambda *_: e.repo,
    )
    assert codigo == 0
    datos = json.loads(salida.getvalue())
    assert datos["number"] == 1 and datos["state"] == "BUSCANDO"
    assert datos["retailers"][TP] == {"state": "PENDIENTE", "text": "sin respuesta todavía"}
    assert ALIAS not in salida.getvalue()
    # Con la configuración "3" no hay búsqueda por artículo.
    from config_v3 import configuracion_v3, datos_v3, texto

    ruta.write_text(texto(datos_v3()), encoding="utf-8")
    del configuracion_v3
    assert (
        cli.main(
            ["solicitud", "estado", "1"],
            entorno={"OIP_CONFIG": str(ruta)},
            salida=io.StringIO(),
            errores=io.StringIO(),
            repositorio_busqueda=lambda *_: e.repo,
        )
        == 2
    )


def _texto_config() -> str:
    from config_v3 import poner, texto
    from config_v4 import datos_v4

    datos = datos_v4()
    for ruta, valor in {
        "acquisition__phase": 1,
        "acquisition__authorized_host": EQUIPO,
        f"retailers__{TP}__active": True,
        f"retailers__{TP}__terms_reviewed_on": HOY,
    }.items():
        poner(datos, ruta.split("__"), valor)
    return texto(datos)
