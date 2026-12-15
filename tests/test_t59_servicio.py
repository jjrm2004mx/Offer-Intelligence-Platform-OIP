"""T59: servicio ``oip-avisos`` (CMP-54; design.md §2, §3; CTR-20, CTR-22).

``Servicio.tick`` de punta a punta con ``RepositorioMemoria`` (parte B),
``RepositorioAvisosMemoria``, reloj falso y ``EmisorFalso``: C1 (B1 en una tienda de Zona 1,
viaje de $79.19), C11 (Telegram falla siempre), C7 (B4 en el resumen de las 18:00), C14 (a)
(precios distintos) y el reinicio a mitad de los reintentos; la CLI con ``capsys``. Datos
sintéticos (comercio ``tienda-prueba``, URLs de example.com): ninguna prueba abre la red ni
consulta un comercio.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

import lectura_datos as datos
import test_t06_tester as t06
import test_t49_configuracion_v2 as t49
from config_tienda_prueba import BASE, SUCURSAL_PRUEBA, TIENDA_PRUEBA, con_sucursales_prueba
from oip import cli
from oip.avisos.decision import TipoDecision
from oip.avisos.mensajes import NO_CONFIRMADO, PREFIJO_DESARROLLO
from oip.avisos.servicio import ErrorArranque, Servicio
from oip.avisos.telegram import CodigoFalla, EmisorFalso
from oip.catalogos import (
    CalidadPrecio,
    Canal,
    Confianza,
    EstadoDisponibilidad,
    Identificacion,
    Nivel,
    Resultado,
    TipoRegistro,
)
from oip.configuracion import cargar_configuracion_texto
from oip.entradas.capturas import leer_captura
from oip.evaluacion.contexto import ContextoEvaluacion, ObservacionRegistrada, ObservacionUsada
from oip.persistencia.avisos import (
    ClaseAviso,
    ReConsultaGuardada,
    RepositorioAvisosMemoria,
    RepositorioAvisosPostgres,
    TipoAvisoDeTienda,
)
from oip.persistencia.repositorios import (
    CapturaNueva,
    Carga,
    IdentificadorProducto,
    ObservacionNueva,
    Producto,
    Publicacion,
    RepositorioMemoria,
    RepositorioPostgres,
    crear_motor,
)
from oip.viajes.reconsulta import ReConsultaSinParteA
from oip.viajes.rutas import Recomendacion

D = Decimal
TIJUANA = ZoneInfo("America/Tijuana")
MIN = dt.timedelta(minutes=1)
HORA = dt.timedelta(hours=1)
#: 10:00 en Tijuana (UTC−8 en diciembre).
T = dt.datetime(2026, 12, 14, 10, 0, tzinfo=TIJUANA)
URL = "https://oip.ejemplo.test"
SIERRA = UUID(int=0x5901)
PUB_SIERRA = UUID(int=0x5911)
TALADRO = UUID(int=0x5902)
PUB_TALADRO = UUID(int=0x5912)
CARGA = UUID(int=0x59C1)


def _texto_config(chat_id: int = 123456789) -> str:
    """La configuración "2" de las pruebas con la sucursal ``tp-cv`` a 12 km de la garita (Zona
    1) y el viaje típico de RN-008 v2 §5: 50 km ida y vuelta y 1 h de manejo (costo $55)."""
    texto = t49._texto_v2().replace("trip_km: 50.5", "trip_km: 50", 1)
    return texto.replace("chat_id: 123456789", f"chat_id: {chat_id}", 1)


CONFIG = cargar_configuracion_texto(_texto_config(), origen="T59")


class Ids:
    def __init__(self) -> None:
        self.n = 0

    def __call__(self) -> UUID:
        self.n += 1
        return UUID(int=0x59_0000_0000 + self.n)


class Reloj:
    def __init__(self, ahora: dt.datetime) -> None:
        self.ahora = ahora

    def __call__(self) -> dt.datetime:
        return self.ahora


# --- Datos de la parte B -----------------------------------------------------------------


class Datos:
    """Un repositorio de la parte B (por omisión, ``RepositorioMemoria``) con la configuración,
    una carga y las evaluaciones que se agreguen (B1 en tienda, B4 en línea)."""

    def __init__(self, repo=None) -> None:
        self.repo = RepositorioMemoria() if repo is None else repo
        version, _ = self.repo.guardar_version_configuracion(CONFIG, cargada_en=T - 10 * HORA)
        self.id_config = version.id
        self.repo.iniciar_carga(
            Carga(CARGA, "t59.csv", t06._h(59), "csv", T - 9 * HORA, self.id_config)
        )
        self.n_obs = 0
        self.n_eval = 0
        self.n_captura = 0

    def _observar(
        self, producto, publicacion, extraida, *, modelo, **cambios
    ) -> ObservacionRegistrada:
        self.n_obs += 1
        url = f"https://tienda.example.com/p/t59-{publicacion.int:x}"
        observacion = t06._obs(
            extraida.isoformat(),
            precio=cambios.pop("precio", "29.00"),
            productUrl=url,
            brand="MarcaT",
            model=modelo,
            **{"storeCode": SUCURSAL_PRUEBA, **cambios},
        )
        id_ = UUID(int=0x59_1000 + self.n_obs)
        nuevo = self.repo.leer_producto(producto) is None
        registrada = ObservacionRegistrada(observacion, id_, publicacion, producto)
        self.repo.guardar_observacion(
            ObservacionNueva(
                registrada=registrada,
                identificacion=Identificacion.CONFIRMED,
                clave_idempotencia=f"t59|{id_.int}",
                origen="worker",
                recibida_en=extraida,
                producto=Producto(producto, extraida, "MarcaT", modelo) if nuevo else None,
                identificadores=(
                    (IdentificadorProducto("brand_model", f"marcat|{modelo.lower()}"),)
                    if nuevo
                    else ()
                ),
                publicacion=(
                    Publicacion(
                        publicacion, producto, TIENDA_PRUEBA, url, extraida, SUCURSAL_PRUEBA
                    )
                    if nuevo
                    else None
                ),
            )
        )
        return registrada

    def evaluar(
        self,
        evaluada: dt.datetime,
        *,
        producto=SIERRA,
        publicacion=PUB_SIERRA,
        modelo="T-59A",
        nivel=Nivel.MUY_RECOMENDABLE,
        extraida=None,
        canales=None,
        canal=Canal.AMAZON,
        **cambios_obs,
    ) -> UUID:
        """B1 (Amazon, $134.19, Muy recomendable) en ``tp-cv`` evaluada a ``evaluada``; el dato
        de la tienda es de 2 h antes ("4 disponibles"), salvo que se cambie."""
        extraida = evaluada - 2 * HORA if extraida is None else extraida
        cambios_obs.setdefault(
            "availability", {"state": "in_stock", "quantity": 4, "scope": "store"}
        )
        oferta = self._observar(producto, publicacion, extraida, modelo=modelo, **cambios_obs)
        self.n_eval += 1
        id_ = UUID(int=0x59_5000 + self.n_eval)
        contexto = ContextoEvaluacion(
            id_evaluacion=id_,
            instante=evaluada,
            configuracion=CONFIG,
            id_version_configuracion=self.id_config,
            oferta=oferta,
        )
        if canales is None:
            canales = (datos._canal_amazon_b1(), datos._canal_local_b1())
        canales = tuple(
            dataclasses.replace(c, nivel=nivel, nivel_calculado=nivel) if c.nivel is not None else c
            for c in canales
        )
        registro = t06._registro(
            0,
            evaluada,
            self.id_config,
            id=id_,
            id_observacion_oferta=oferta.id,
            id_publicacion=publicacion,
            id_producto=producto,
            versiones_rn=contexto.versiones_rn,
            resultado=Resultado.NIVEL_ASIGNADO,
            calidad_precio=CalidadPrecio.OFERTA_EXCEPCIONAL,
            confianza=Confianza.ALTA,
            canal_elegido=canal,
            nivel_aviso=nivel,
            canal_aviso=canal,
            canales=canales,
            observaciones_usadas=(ObservacionUsada(oferta.id, extraida),),
            entrada=contexto,
        )
        self.repo.guardar_evaluacion(registro)
        return id_

    def visitar(self, evaluacion: UUID, resultado: str, visitada, capturada) -> None:
        self.n_captura += 1
        id_ = UUID(int=0x59_A000 + self.n_captura)
        captura = leer_captura(
            TipoRegistro.STORE_VISIT,
            {
                "storeCode": SUCURSAL_PRUEBA,
                "evaluationId": str(evaluacion),
                "result": resultado,
                "visitedAt": visitada.isoformat(),
            },
            zona="America/Tijuana",
        )
        assert self.repo.guardar_captura(
            CapturaNueva(
                id=id_,
                captura=captura,
                huella=f"{id_.int:064x}",
                id_carga=CARGA,
                capturada_en=capturada,
            )
        )


_PARAMS = ["memoria", pytest.param("postgres", marks=pytest.mark.integracion)]


@pytest.fixture(params=_PARAMS)
def par(request):
    """``(Datos, RepositorioAvisos)`` en memoria y en PostgreSQL (``integracion``: la misma
    prueba sobre las tablas reales, con la base desechable de ``OIP_TEST_DATABASE_URL``)."""
    if request.param == "memoria":
        d = Datos()
        yield d, RepositorioAvisosMemoria(d.repo)
        return
    motor = crear_motor(t06._url())
    t06._limpiar(motor)
    try:
        t06._alembic(motor, "upgrade", "head")
        yield Datos(RepositorioPostgres(motor)), RepositorioAvisosPostgres(motor)
    finally:
        t06._limpiar(motor)
        motor.dispose()


def _servicio(d: Datos, avisos, emisor, *, desde=T - HORA, desarrollo=False, config=CONFIG):
    return Servicio(
        d.repo,
        avisos,
        config,
        emisor,
        ReConsultaSinParteA(),
        "America/Tijuana",
        url_tablero=URL,
        desarrollo=desarrollo,
        desde=desde,
        nuevo_id=Ids(),
    )


def _correr(servicio: Servicio, reloj: Reloj, desde: dt.datetime, hasta: dt.datetime, paso=30):
    """Una vuelta cada ``paso`` segundos de ``desde`` a ``hasta`` (inclusive), como ``correr``."""
    t = desde
    while t <= hasta:
        reloj.ahora = t
        servicio.tick(t)
        t += dt.timedelta(seconds=paso)


# --- C1 ----------------------------------------------------------------------------------


@pytest.mark.scenario("C1")
def test_c1_viaje_ir_de_79_19_sin_llamada_y_aviso_inmediato_entregado_en_el_primer_tick(par):
    d, avisos = par
    b1 = d.evaluar(T - 5 * MIN)
    reloj = Reloj(T)
    emisor = EmisorFalso([True], reloj=reloj)
    resultado = _servicio(d, avisos, emisor).tick(T)

    (estado,) = avisos.estados_de_viaje()
    assert (estado.evaluacion, estado.recomendacion, estado.confianza) == (
        b1,
        Recomendacion.IR,
        Confianza.ALTA,
    )
    viaje = avisos.leer_viaje(estado.viaje)
    assert (viaje.costo, viaje.ganancia_oportunidades, viaje.ganancia_viaje) == (
        D("55.00"),
        D("134.19"),
        D("79.19"),
    )
    assert viaje.llamar is False  # $79.19 < $100
    assert viaje.tiendas == (SUCURSAL_PRUEBA,)

    decision = avisos.decision(b1)
    assert decision.decision is TipoDecision.INMEDIATO
    aviso = avisos.leer_aviso(decision.aviso)
    assert (aviso.clase, aviso.entregado_en, aviso.intentos) == (ClaseAviso.INMEDIATO, T, 1)
    assert [i.ok for i in avisos.intentos(aviso.id)] == [True]
    ((html, botones),) = emisor.enviados
    assert botones is None
    assert html == aviso.cuerpo
    assert html.splitlines() == [
        "✅ <b>Muy recomendable</b> · Amazon",
        "<b>MarcaT T-59A</b>",
        "tienda-prueba · tp-cv (Zona 1) · Confianza Alta · hace 2 h",
        "Viaje: ir · ganancia <code>$79.19</code> · costo <code>$55.00</code>",
        "Mejor ganancia: Amazon <code>$134.19</code> · Mejor nivel: Amazon",
        "⚠️ Revisar retiros antes de comprar",
        f'<a href="{URL}/evaluaciones/{b1}">Abrir en OIP</a>',
    ]
    assert (resultado.decisiones, resultado.envios, resultado.entregados, resultado.viajes) == (
        1,
        1,
        1,
        1,
    )


@pytest.mark.scenario("C1")
def test_c1_otro_tick_no_repite_el_aviso_ni_el_viaje():
    d = Datos()
    d.evaluar(T - 5 * MIN)
    avisos = RepositorioAvisosMemoria(d.repo)
    reloj = Reloj(T)
    servicio = _servicio(d, avisos, EmisorFalso([True], reloj=reloj))
    _correr(servicio, reloj, T, T + 10 * MIN)  # el guion solo tiene un intento
    assert len(avisos.filas(avisos_tablas().trip)) == 1
    assert len(avisos.filas(avisos_tablas().alert)) == 1


def avisos_tablas():
    from oip.persistencia.avisos import tablas

    return tablas


@pytest.mark.scenario("C1")
def test_c1_con_confianza_media_el_aviso_recomienda_llamar(par):
    d, avisos = par
    d.evaluar(T - 5 * MIN, availability={"state": "in_stock", "scope": "store"})  # sin número
    reloj = Reloj(T)
    emisor = EmisorFalso([True], reloj=reloj)
    _servicio(d, avisos, emisor).tick(T)
    (estado,) = avisos.estados_de_viaje()
    assert (estado.recomendacion, estado.confianza) == (Recomendacion.IR, Confianza.MEDIA)
    assert avisos.leer_viaje(estado.viaje).llamar is True  # Media y $79.19 ≥ $50
    ((html, _),) = emisor.enviados
    assert "Confianza Media" in html
    assert (
        "Viaje: ir · ganancia <code>$79.19</code> · costo <code>$55.00</code> · llamar antes de ir"
        in html
    )


def test_modo_desarrollo_antepone_el_prefijo():
    d = Datos()
    d.evaluar(T - 5 * MIN)
    avisos = RepositorioAvisosMemoria(d.repo)
    emisor = EmisorFalso([True], reloj=Reloj(T))
    _servicio(d, avisos, emisor, desarrollo=True).tick(T)
    assert emisor.enviados[0][0].splitlines()[0] == PREFIJO_DESARROLLO


def test_oip_avisos_desde_excluye_las_evaluaciones_anteriores(par):
    d, avisos = par
    vieja = d.evaluar(T - 2 * HORA)
    emisor = EmisorFalso([], reloj=Reloj(T))
    _servicio(d, avisos, emisor, desde=T - HORA).tick(T)
    assert avisos.decision(vieja) is None
    assert emisor.enviados == []
    # El viaje sí se arma (el tablero lo muestra); solo no se avisa.
    assert [e.recomendacion for e in avisos.estados_de_viaje()] == [Recomendacion.IR]


def test_no_paga_el_viaje_queda_en_espera_sin_aviso_y_se_vuelve_a_decidir(par):
    d, avisos = par
    # Venta local en la tienda: $42.96 − $55 < $50 → en espera (C3, B2 sola).
    taladro = d.evaluar(
        T - 5 * MIN,
        producto=TALADRO,
        publicacion=PUB_TALADRO,
        modelo="T-59B",
        canales=(datos._canal_local_b2(),),
        canal=Canal.LOCAL,
    )
    emisor = EmisorFalso([True], reloj=Reloj(T))
    servicio = _servicio(d, avisos, emisor)
    servicio.tick(T)
    (estado,) = avisos.estados_de_viaje()
    assert estado.recomendacion is Recomendacion.EN_ESPERA
    assert estado.primera_espera_en == T
    assert estado.espera_hasta == T + 2 * dt.timedelta(days=1)
    assert avisos.decision(taladro).decision is TipoDecision.EN_ESPERA
    servicio.tick(T + MIN)
    # Sigue en espera: la decisión y la primera espera no se mueven.
    assert avisos.decision(taladro).decidida_en == T
    assert avisos.estados_de_viaje()[0].primera_espera_en == T
    # Al vencer la espera: no ir.
    servicio.tick(T + 2 * dt.timedelta(days=1))
    assert avisos.estados_de_viaje()[0].recomendacion is Recomendacion.NO_IR
    assert avisos.decision(taladro).decision is TipoDecision.NO_IR
    # Nada se avisó, y el resumen de las 8:00 de ese día no sale: estaría vacío.
    assert emisor.enviados == []


# --- C11 y reinicio ----------------------------------------------------------------------


def _intentos(avisos, b1):
    decision = avisos.decision(b1)
    return avisos.leer_aviso(decision.aviso), avisos.intentos(decision.aviso)


@pytest.mark.scenario("C11")
def test_c11_telegram_falla_siempre_reintenta_a_1_5_y_15_min_y_queda_no_entregado(par):
    d, avisos = par
    b1 = d.evaluar(T - 5 * MIN)
    reloj = Reloj(T)
    emisor = EmisorFalso([CodigoFalla.RED] * 4, reloj=reloj)
    servicio = _servicio(d, avisos, emisor)
    _correr(servicio, reloj, T, T + 20 * MIN)

    aviso, intentos = _intentos(avisos, b1)
    assert [i.intentado_en for i in intentos] == [T, T + MIN, T + 5 * MIN, T + 15 * MIN]
    assert {i.codigo_error for i in intentos} == {"RED"}
    assert (aviso.intentos, aviso.entregado_en, aviso.no_entregado_en) == (4, None, T + 15 * MIN)
    assert aviso.proximo_intento is None
    # "Aviso no entregado" en el tablero y su lugar liberado (S-29, S-32).
    ventana = avisos.ventana(T + 15 * MIN, CONFIG.contenido)
    assert ventana.no_entregadas == (b1,)
    assert ventana.cuenta(T + 15 * MIN) == 0
    assert ventana.cuenta(T + 15 * MIN - dt.timedelta(microseconds=1)) == 1
    assert emisor.pendientes == 0


@pytest.mark.scenario("C11")
def test_c11_un_servicio_nuevo_a_mitad_de_los_reintentos_sigue_con_el_siguiente_intento(par):
    d, avisos = par
    b1 = d.evaluar(T - 5 * MIN)
    reloj = Reloj(T)
    primero = EmisorFalso([CodigoFalla.TIEMPO] * 2, reloj=reloj)
    _correr(_servicio(d, avisos, primero), reloj, T, T + 2 * MIN)
    assert [i.intentado_en for i in _intentos(avisos, b1)[1]] == [T, T + MIN]

    # Reinicio: otro servicio sobre los mismos repositorios; el tercer intento entrega.
    segundo = EmisorFalso([True], reloj=reloj)
    _correr(
        _servicio(d, avisos, segundo),
        reloj,
        T + 2 * MIN + 30 * dt.timedelta(seconds=1),
        T + 20 * MIN,
    )
    aviso, intentos = _intentos(avisos, b1)
    assert [(i.intentado_en, i.ok) for i in intentos] == [
        (T, False),
        (T + MIN, False),
        (T + 5 * MIN, True),
    ]
    assert (aviso.entregado_en, aviso.intentos, aviso.proximo_intento) == (T + 5 * MIN, 3, None)
    assert len(segundo.enviados) == 1 and segundo.enviados[0][0] == primero.enviados[0][0]


def test_un_tick_fallido_se_registra_sin_datos_y_correr_sigue(caplog):
    d = Datos()
    d.evaluar(T - 5 * MIN)
    avisos = RepositorioAvisosMemoria(d.repo)
    reloj = Reloj(T)

    class Roto:
        def enviar(self, html, botones=None):
            raise RuntimeError("secreto-que-no-debe-salir")

    servicio = _servicio(d, avisos, Roto())
    pausas = []
    servicio.correr(reloj, 30, dormir=pausas.append, vueltas=3)
    assert pausas == [30, 30]
    mensajes = [r.getMessage() for r in caplog.records]
    assert (
        mensajes
        == [
            "oip-avisos: falló el paso envios (RuntimeError)",
            "oip-avisos: falló una vuelta (ErrorDeVuelta)",
        ]
        * 3
    )
    assert all("secreto" not in m for m in mensajes)
    # Los demás pasos sí corrieron: el viaje y la decisión quedaron guardados.
    assert avisos.estados_de_viaje()[0].recomendacion is Recomendacion.IR
    assert avisos.decision(UUID(int=0x59_5001)).decision is TipoDecision.INMEDIATO


def test_una_evaluacion_que_no_se_puede_decidir_no_detiene_a_las_demas(caplog):
    d = Datos()
    rara = d.evaluar(T - 6 * MIN, producto=TALADRO, publicacion=PUB_TALADRO, modelo="T-59B")
    b1 = d.evaluar(T - 5 * MIN)
    avisos = RepositorioAvisosMemoria(d.repo)
    reloj = Reloj(T)
    emisor = EmisorFalso([True], reloj=reloj)
    servicio = _servicio(d, avisos, emisor)
    original = servicio._cuerpo_inmediato

    def cuerpo(decision, *args):
        if decision.oportunidades[0].evaluacion == rara:
            raise ValueError("dato raro")
        return original(decision, *args)

    servicio._cuerpo_inmediato = cuerpo
    servicio.tick(T)
    assert avisos.decision(rara) is None  # se reintenta en la siguiente vuelta
    assert avisos.decision(b1).decision is TipoDecision.INMEDIATO
    assert len(emisor.enviados) == 1
    assert [r.getMessage() for r in caplog.records] == [
        "oip-avisos: no se pudo decidir una evaluación (ValueError)"
    ]


# --- C7: resumen ---------------------------------------------------------------------------


@pytest.mark.scenario("C7")
def test_c7_b4_sale_en_el_resumen_de_las_18_y_no_cuenta_en_la_ventana(par):
    d, avisos = par
    once = T.replace(hour=11)
    b4 = d.evaluar(
        once,
        nivel=Nivel.RECOMENDABLE,
        purchaseMode="envio",
        storeCode=None,
        availability={"state": "in_stock_confirmed", "scope": "online"},
        extraida=once - HORA,
    )
    reloj = Reloj(once)
    emisor = EmisorFalso([True], reloj=reloj)
    servicio = _servicio(d, avisos, emisor, desde=T)
    servicio.tick(once)
    decision = avisos.decision(b4)
    assert (decision.decision, decision.aviso) == (TipoDecision.RESUMEN, None)
    assert emisor.enviados == []

    dieciocho = T.replace(hour=18)
    reloj.ahora = dieciocho - dt.timedelta(seconds=30)
    servicio.tick(reloj.ahora)
    assert emisor.enviados == []  # antes de las 18:00 no sale
    reloj.ahora = dieciocho
    servicio.tick(dieciocho)
    ((html, _),) = emisor.enviados
    assert html.splitlines()[0] == "👍 <b>Resumen 18:00</b> · 1 recomendable"
    assert "<b>MarcaT T-59A</b> · tienda-prueba en línea" in html
    resumen = avisos.leer_aviso(avisos.decision(b4).aviso)
    assert resumen.clase is ClaseAviso.RESUMEN
    assert resumen.ranura_resumen == dieciocho.astimezone(dt.UTC)
    assert resumen.entregado_en == dieciocho
    assert avisos.resumen_enviado(dieciocho)
    # El resumen no cuenta en la ventana.
    assert avisos.ventana(dieciocho, CONFIG.contenido).cuenta(dieciocho) == 0
    # Otro tick a las 18:00:30 no lo repite (el guion ya no tiene intentos).
    reloj.ahora = dieciocho + dt.timedelta(seconds=30)
    servicio.tick(reloj.ahora)
    assert len(emisor.enviados) == 1


def test_el_resumen_fallido_se_reintenta_y_no_se_arma_otro():
    d = Datos()
    once = T.replace(hour=11)
    d.evaluar(
        once,
        nivel=Nivel.RECOMENDABLE,
        purchaseMode="envio",
        storeCode=None,
        availability={"state": "in_stock_confirmed", "scope": "online"},
        extraida=once - HORA,
    )
    avisos = RepositorioAvisosMemoria(d.repo)
    dieciocho = T.replace(hour=18)
    reloj = Reloj(dieciocho)
    emisor = EmisorFalso([CodigoFalla.HTTP_5XX, True], reloj=reloj)
    servicio = _servicio(d, avisos, emisor, desde=T)
    servicio.tick(once)
    _correr(servicio, reloj, dieciocho, dieciocho + 3 * MIN)
    resumen = avisos.leer_aviso(avisos.filas(avisos_tablas().alert)[0]["id"])
    assert [i.intentado_en for i in avisos.intentos(resumen.id)] == [dieciocho, dieciocho + MIN]
    assert avisos.leer_aviso(resumen.id).entregado_en == dieciocho + MIN
    assert len(avisos.filas(avisos_tablas().alert)) == 1


# --- C14 (a): aviso de tienda ------------------------------------------------------------


@pytest.mark.scenario("C14 (a)")
def test_c14_a_la_segunda_visita_con_precio_distinto_manda_un_aviso_de_tienda_una_vez(par):
    d, avisos = par
    # Una oportunidad de envío para que el aviso de tienda sea lo único de tienda física.
    b1 = d.evaluar(T - 3 * dt.timedelta(days=1))
    dia = dt.timedelta(days=1)
    d.visitar(b1, "found", T - 3 * dia, T - 3 * dia + MIN)
    d.visitar(b1, "different_price", T - 2 * dia, T - 2 * dia + MIN)
    d.visitar(b1, "found", T - dia, T - dia + MIN)
    reloj = Reloj(T)
    emisor = EmisorFalso([True], reloj=reloj)
    servicio = _servicio(d, avisos, emisor, desde=T)  # B1 es anterior: no se avisa
    servicio.tick(T)
    assert emisor.enviados == []
    assert avisos.avisos_de_tienda() == ()

    d.visitar(b1, "different_price", T + 5 * MIN, T + 10 * MIN)
    reloj.ahora = T + 10 * MIN
    servicio.tick(reloj.ahora)
    ((html, _),) = emisor.enviados
    assert html == "🏬 tp-cv: 2 de las últimas 4 visitas con precio distinto al de la página"
    (aviso_tienda,) = avisos.avisos_de_tienda(abiertos=True)
    assert (aviso_tienda.tienda, aviso_tienda.tipo, aviso_tienda.levantado_en) == (
        SUCURSAL_PRUEBA,
        TipoAvisoDeTienda.PRECIOS_DISTINTOS,
        T + 10 * MIN,
    )
    mensaje = avisos.leer_aviso(aviso_tienda.aviso)
    assert (mensaje.clase, mensaje.entregado_en) == (ClaseAviso.TIENDA, T + 10 * MIN)
    # Se envía una vez: otro tick no lo repite.
    reloj.ahora = T + 11 * MIN
    servicio.tick(reloj.ahora)
    assert len(emisor.enviados) == 1
    # Deja de cumplirse (2 found más: 1 distinta en las últimas 5... y otra) → se limpia.
    d.visitar(b1, "found", T + 12 * MIN, T + 12 * MIN)
    d.visitar(b1, "found", T + 13 * MIN, T + 13 * MIN)
    d.visitar(b1, "found", T + 14 * MIN, T + 14 * MIN)
    reloj.ahora = T + 15 * MIN
    servicio.tick(reloj.ahora)
    assert avisos.avisos_de_tienda(abiertos=True) == ()
    assert len(emisor.enviados) == 1


def test_tienda_sin_distancia_queda_no_ir_y_pide_la_distancia_en_el_resumen():
    texto = _texto_config().replace(
        f"  {SUCURSAL_PRUEBA}: {{retailer: tienda-prueba, garita_km: 12, trip_km: 50,"
        " trip_drive_hours: 1}",
        f"  {SUCURSAL_PRUEBA}: {{retailer: tienda-prueba}}",
        1,
    )
    config = cargar_configuracion_texto(texto, origen="T59 sin distancia")
    d = Datos()
    b1 = d.evaluar(T - 5 * MIN)
    avisos = RepositorioAvisosMemoria(d.repo)
    dieciocho = T.replace(hour=18)
    reloj = Reloj(T)
    emisor = EmisorFalso([True], reloj=reloj)
    servicio = _servicio(d, avisos, emisor, config=config)
    servicio.tick(T)
    (estado,) = avisos.estados_de_viaje()
    assert (estado.recomendacion, estado.motivo.value) == (Recomendacion.NO_IR, "SIN_DISTANCIA")
    assert avisos.decision(b1).decision is TipoDecision.NO_IR
    (abierto,) = avisos.avisos_de_tienda(abiertos=True)
    assert abierto.tipo is TipoAvisoDeTienda.SIN_DISTANCIA
    reloj.ahora = dieciocho
    servicio.tick(dieciocho)
    ((html, _),) = emisor.enviados
    assert "Registra la distancia de tp-cv" in html


# --- Re-consulta (C8 por la CLI del servicio) --------------------------------------------


def test_reconsultar_sin_parte_a_guarda_la_falla_y_el_siguiente_tick_marca_no_confirmado(par):
    d, avisos = par
    b1 = d.evaluar(T - 5 * MIN)
    reloj = Reloj(T)
    emisor = EmisorFalso([], reloj=reloj)
    servicio = _servicio(d, avisos, emisor, desde=T + HORA)  # sin avisos en esta prueba
    servicio.tick(T)
    (guardada,) = servicio.reconsultar(SUCURSAL_PRUEBA, T + MIN)
    assert (guardada.ok, guardada.codigo_error, guardada.publicacion) == (
        False,
        "SIN_PARTE_A",
        PUB_SIERRA,
    )
    assert servicio.reconsultar("otra-tienda", T + MIN) == ()
    servicio.tick(T + 2 * MIN)
    (estado,) = avisos.estados_de_viaje()
    assert (estado.evaluacion, estado.sin_confirmar, estado.confianza) == (b1, True, Confianza.ALTA)


def test_un_aviso_de_viaje_sin_confirmar_lo_dice(par):
    d, avisos = par
    b1 = d.evaluar(T - 5 * MIN)
    reloj = Reloj(T)
    # Primero un servicio que todavía no avisa a B1 arma el viaje y re-consulta (falla).
    previo = _servicio(d, avisos, EmisorFalso([], reloj=reloj), desde=T + HORA)
    previo.tick(T)
    previo.reconsultar(SUCURSAL_PRUEBA, T + MIN)
    emisor = EmisorFalso([True], reloj=reloj)
    _servicio(d, avisos, emisor).tick(T + 2 * MIN)
    assert avisos.decision(b1).decision is TipoDecision.INMEDIATO
    ((html, _),) = emisor.enviados
    assert NO_CONFIRMADO in html.splitlines()


# --- Arranque ----------------------------------------------------------------------------


def test_el_servicio_no_arranca_con_la_configuracion_1_ni_con_chat_id_0():
    d = Datos()
    with pytest.raises(ErrorArranque, match="esquema 1"):
        _servicio(d, RepositorioAvisosMemoria(d.repo), EmisorFalso([]), config=t06.CONFIG)
    cero = cargar_configuracion_texto(_texto_config(chat_id=0), origen="T59 chat 0")
    with pytest.raises(ErrorArranque, match="chat_id es 0"):
        _servicio(d, RepositorioAvisosMemoria(d.repo), EmisorFalso([]), config=cero)
    with pytest.raises(TypeError):
        _servicio(d, RepositorioAvisosMemoria(d.repo), EmisorFalso([])).tick(T.replace(tzinfo=None))


# --- CLI ---------------------------------------------------------------------------------


@pytest.fixture
def entorno(tmp_path):
    ruta = tmp_path / "oip-config.yaml"
    ruta.write_text(_texto_config(), encoding="utf-8")
    return {
        "OIP_CONFIG": str(ruta),
        "OIP_AVISOS_URL_TABLERO": URL,
        "OIP_AVISOS_DESDE": (T - HORA).isoformat(),
    }


def _oip(argv, entorno, d, avisos, emisor, reloj, **extra):
    return cli.main(
        argv,
        entorno=entorno,
        reloj=reloj,
        repositorio_avisos=lambda _entorno, _secretos: avisos,
        emisor=lambda _config, _secretos: emisor,
        secretos=Path("/no-existe"),
        **extra,
    )


@pytest.mark.parametrize("accion", [["avisos", "correr"], ["avisos", "tick"], ["avisos", "prueba"]])
def test_cli_chat_id_0_o_esquema_1_sale_con_2_y_un_mensaje_claro(accion, tmp_path, capsys):
    d = Datos()
    for texto, esperado in (
        (_texto_config(chat_id=0), "chat_id es 0"),
        (con_sucursales_prueba(BASE.read_text(encoding="utf-8")), "esquema 1"),
    ):
        ruta = tmp_path / "oip-config.yaml"
        ruta.write_text(texto, encoding="utf-8")
        entorno = {"OIP_CONFIG": str(ruta), "OIP_AVISOS_URL_TABLERO": URL}
        codigo = _oip(
            accion, entorno, d, RepositorioAvisosMemoria(d.repo), EmisorFalso([]), Reloj(T)
        )
        assert codigo == 2
        assert esperado in capsys.readouterr().err


@pytest.mark.parametrize(
    ("variable", "valor", "mensaje"),
    [
        ("OIP_CONFIG", "", "falta la variable de entorno OIP_CONFIG"),
        ("OIP_AVISOS_URL_TABLERO", "", "falta la variable de entorno OIP_AVISOS_URL_TABLERO"),
        ("OIP_AVISOS_URL_TABLERO", "ftp://x", "OIP_AVISOS_URL_TABLERO"),
        ("OIP_AVISOS_MODO", "pruebas", "OIP_AVISOS_MODO"),
        ("OIP_AVISOS_PAUSA_S", "cero", "OIP_AVISOS_PAUSA_S"),
        ("OIP_AVISOS_PAUSA_S", "0", "OIP_AVISOS_PAUSA_S"),
        ("OIP_AVISOS_DESDE", "2026-12-14T10:00:00", "OIP_AVISOS_DESDE"),
    ],
)
def test_cli_una_variable_invalida_sale_con_2_sin_su_valor(
    entorno, capsys, variable, valor, mensaje
):
    d = Datos()
    entorno = {**entorno, variable: valor}
    codigo = _oip(
        ["avisos", "tick"], entorno, d, RepositorioAvisosMemoria(d.repo), EmisorFalso([]), Reloj(T)
    )
    assert codigo == 2
    err = capsys.readouterr().err
    assert mensaje in err
    if len(valor) > 2:
        assert valor not in err


def test_cli_configuracion_ilegible_sale_con_1(entorno, capsys):
    d = Datos()
    entorno = {**entorno, "OIP_CONFIG": "/no-existe/oip-config.yaml"}
    codigo = _oip(
        ["avisos", "tick"], entorno, d, RepositorioAvisosMemoria(d.repo), EmisorFalso([]), Reloj(T)
    )
    assert codigo == 1
    assert "no se pudo leer la configuración (oip-config.yaml)" in capsys.readouterr().err


def test_cli_tick_con_ahora_hace_una_vuelta_e_imprime_lo_que_hizo(entorno, capsys):
    d = Datos()
    d.evaluar(T - 5 * MIN)
    avisos = RepositorioAvisosMemoria(d.repo)
    emisor = EmisorFalso([True], reloj=Reloj(T))
    codigo = _oip(
        ["avisos", "tick", "--ahora", T.isoformat()], entorno, d, avisos, emisor, Reloj(T + HORA)
    )
    assert codigo == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida == {
        "at": T.astimezone(dt.UTC).isoformat(),
        "decisions": 1,
        "attempts": 1,
        "delivered": 1,
        "trips": 1,
    }


def test_cli_correr_da_una_vuelta_por_pausa(entorno, capsys):
    d = Datos()
    d.evaluar(T - 5 * MIN)
    avisos = RepositorioAvisosMemoria(d.repo)
    reloj = Reloj(T)
    emisor = EmisorFalso([True], reloj=reloj)
    pausas = []

    def dormir(segundos):
        pausas.append(segundos)
        reloj.ahora += dt.timedelta(seconds=segundos)

    entorno = {**entorno, "OIP_AVISOS_PAUSA_S": "15", "OIP_AVISOS_MODO": "desarrollo"}
    codigo = _oip(["avisos", "correr"], entorno, d, avisos, emisor, reloj, dormir=dormir, vueltas=3)
    assert codigo == 0
    assert pausas == [15.0, 15.0]
    assert len(emisor.enviados) == 1
    assert emisor.enviados[0][0].startswith(PREFIJO_DESARROLLO)


def test_cli_prueba_manda_un_mensaje_con_el_prefijo_y_sin_base(entorno, capsys):
    reloj = Reloj(T)
    emisor = EmisorFalso([True, CodigoFalla.HTTP_429], reloj=reloj)

    def sin_base(_entorno, _secretos):
        raise AssertionError("oip avisos prueba no usa la base")

    for esperado, codigo_esperado in (
        ({"delivered": True, "errorCode": None}, 0),
        ({"delivered": False, "errorCode": "HTTP_429"}, 1),
    ):
        codigo = cli.main(
            ["avisos", "prueba"],
            entorno=entorno,
            reloj=reloj,
            repositorio_avisos=sin_base,
            emisor=lambda _c, _s: emisor,
        )
        assert codigo == codigo_esperado
        assert json.loads(capsys.readouterr().out) == esperado
    assert all(h.startswith(PREFIJO_DESARROLLO) for h, _ in emisor.enviados)


def test_cli_sin_token_sale_con_1_sin_la_ruta(entorno, capsys, tmp_path):
    d = Datos()
    codigo = cli.main(
        ["avisos", "prueba"],
        entorno=entorno,
        reloj=Reloj(T),
        repositorio_avisos=lambda _e, _s: RepositorioAvisosMemoria(d.repo),
        secretos=tmp_path,
    )
    assert codigo == 1
    err = capsys.readouterr().err
    assert "oip_telegram_token" in err and str(tmp_path) not in err


def test_cli_viaje_reconsultar_guarda_la_falla_y_el_siguiente_tick_marca_no_confirmado(
    entorno, capsys
):
    d = Datos()
    d.evaluar(T - 5 * MIN)
    avisos = RepositorioAvisosMemoria(d.repo)
    reloj = Reloj(T)
    emisor = EmisorFalso([True], reloj=reloj)
    assert (
        _oip(["avisos", "tick", "--ahora", T.isoformat()], entorno, d, avisos, emisor, reloj) == 0
    )
    capsys.readouterr()
    reloj.ahora = T + MIN
    sin_emisor = {k: v for k, v in entorno.items() if k != "OIP_AVISOS_URL_TABLERO"}
    codigo = _oip(
        ["viaje", "reconsultar", "--tienda", SUCURSAL_PRUEBA], sin_emisor, d, avisos, None, reloj
    )
    assert codigo == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida == {
        "store": SUCURSAL_PRUEBA,
        "checks": [{"listingId": str(PUB_SIERRA), "ok": False, "errorCode": "SIN_PARTE_A"}],
    }
    assert (
        _oip(
            ["avisos", "tick", "--ahora", (T + 2 * MIN).isoformat()],
            entorno,
            d,
            avisos,
            emisor,
            reloj,
        )
        == 0
    )
    (estado,) = avisos.estados_de_viaje()
    assert estado.sin_confirmar is True


def test_cli_viaje_reconsultar_exige_la_tienda(entorno):
    d = Datos()
    assert (
        _oip(["viaje", "reconsultar"], entorno, d, RepositorioAvisosMemoria(d.repo), None, Reloj(T))
        == 2
    )


@pytest.mark.scenario("C8")
def test_c8_una_reconsulta_exitosa_saca_de_baja_y_el_viaje_que_pasa_a_ir_se_avisa(par):
    d, avisos = par
    b1 = d.evaluar(T - 5 * MIN, extraida=T - 30 * HORA)  # dato viejo: confianza Baja
    reloj = Reloj(T)
    emisor = EmisorFalso([True], reloj=reloj)
    servicio = _servicio(d, avisos, emisor)
    servicio.tick(T)
    (estado,) = avisos.estados_de_viaje()
    assert (estado.recomendacion, estado.motivo.value) == (Recomendacion.NO_IR, "CONFIANZA_BAJA")
    assert avisos.decision(b1).decision is TipoDecision.NO_IR
    assert emisor.enviados == []
    # La re-consulta (aquí guardada a mano: sin parte A siempre falla) da "4 disponibles".
    avisos.guardar_reconsulta(
        ReConsultaGuardada(
            UUID(int=0x59_E001),
            SUCURSAL_PRUEBA,
            PUB_SIERRA,
            T + MIN,
            ok=True,
            estado=EstadoDisponibilidad.IN_STOCK,
            cantidad=4,
        )
    )
    reloj.ahora = T + 2 * MIN
    servicio.tick(reloj.ahora)
    (estado,) = avisos.estados_de_viaje()
    assert (estado.recomendacion, estado.confianza) == (Recomendacion.IR, Confianza.ALTA)
    assert avisos.decision(b1).decision is TipoDecision.INMEDIATO
    ((html, _),) = emisor.enviados
    assert "tp-cv (Zona 1) · Confianza Alta · hace 1 min" in html


def test_un_resumen_vacio_no_sale_y_lo_decidido_despues_va_en_el_siguiente(par):
    d, avisos = par
    dieciocho = T.replace(hour=18)
    reloj = Reloj(dieciocho)
    emisor = EmisorFalso([True], reloj=reloj)
    servicio = _servicio(d, avisos, emisor, desde=T)
    servicio.tick(dieciocho)
    assert emisor.enviados == [] and not avisos.resumen_enviado(dieciocho)
    # B4 decidida a las 18:10: no despierta al resumen de las 18:00, va en el de las 8:00.
    b4 = d.evaluar(
        dieciocho + 10 * MIN,
        nivel=Nivel.RECOMENDABLE,
        purchaseMode="envio",
        storeCode=None,
        availability={"state": "in_stock_confirmed", "scope": "online"},
        extraida=dieciocho,
    )
    reloj.ahora = dieciocho + 10 * MIN
    servicio.tick(reloj.ahora)
    assert avisos.decision(b4).decision is TipoDecision.RESUMEN
    assert emisor.enviados == []
    ocho = dieciocho + 14 * HORA
    reloj.ahora = ocho
    servicio.tick(ocho)
    ((html, _),) = emisor.enviados
    assert html.splitlines()[0] == "👍 <b>Resumen 08:00</b> · 1 recomendable"
    assert avisos.leer_aviso(avisos.decision(b4).aviso).ranura_resumen == ocho.astimezone(dt.UTC)
