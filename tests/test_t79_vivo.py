"""T79: los servicios usan los valores del tablero sin reiniciarse y sin repetir avisos (CMP-95;
DEC-361, DEC-362).

El recorrido de Rocky, con ``oip-ingesta`` y ``oip-avisos`` de verdad sobre las cinco ofertas de
``configurable_datos``: Jesús guarda un cambio, la ingesta vuelve a calcular y los avisos deciden.
Volver a calcular una oferta no es una oferta nueva: solo avisa si sube de nivel. ``EmisorFalso``
en lugar de Telegram; nada abre la red.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import io
import logging
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

import test_t06_tester as t06
from config_v3 import configuracion_v3, texto
from config_v4 import configuracion_v4, datos_v4
from configurable_datos import AL, OFERTAS, Ids, Tablero, con_rol, producto
from oip import cli
from oip.avisos.decision import TipoDecision
from oip.avisos.servicio import Servicio
from oip.avisos.telegram import CodigoFalla, EmisorFalso
from oip.catalogos import Nivel
from oip.configurable.recalculo import Recalculador
from oip.configurable.servicio import Configurador
from oip.configurable.vigente import ConfiguracionVigente
from oip.ingesta.recepcion import RecepcionIngesta
from oip.persistencia.adquisicion import (
    RepositorioAdquisicionMemoria,
    RepositorioAdquisicionPostgres,
)
from oip.persistencia.avisos import RepositorioAvisosMemoria, RepositorioAvisosPostgres
from oip.persistencia.configurable import RepositorioCambiosPostgres
from oip.persistencia.repositorios import RepositorioPostgres, crear_motor
from oip.viajes.reconsulta import ReConsultaSinParteA
from test_t66_ingesta import TOKEN

MIN, HORA = dt.timedelta(minutes=1), dt.timedelta(hours=1)
COMPRAR_YA = "levels__thresholds__COMPRAR_YA__min_real_discount_pct"
MUY = "levels__thresholds__MUY_RECOMENDABLE__min_real_discount_pct"
RECOMENDABLE = "levels__thresholds__RECOMENDABLE__min_real_discount_pct"
#: Mueve los números de las ofertas sin cambiar el nivel de ninguna.
DEVOLUCIONES = "categories__tools__return_rate__rate_pct"


class Rocky:
    """Los tres servicios sobre una base: el tablero (``t``), la ingesta que vuelve a calcular y
    los avisos."""

    def __init__(self, t: Tablero, avisos, *, base_avisos=None, recalculador=None) -> None:
        self.t = t
        self.ahora = AL
        self.emisor = EmisorFalso([True] * 50, reloj=lambda: self.ahora)
        self.avisos = avisos
        base = t.repo if base_avisos is None else base_avisos
        self.servicio = Servicio(
            base,
            avisos,
            t.version.configuracion,
            self.emisor,
            ReConsultaSinParteA(),
            "America/Tijuana",
            url_tablero="https://oip.ejemplo.test",
            desde=AL - 3 * HORA,
            nuevo_id=Ids(0x7979_0000),
        )
        self.vigente = ConfiguracionVigente(
            base.version_configuracion_activa, self.servicio.usar_configuracion
        )
        self.recalculador = recalculador or Recalculador(t.repo, t.cambios, nuevo_id=t.ids)

    def fallan(self, veces: int) -> None:
        """Los siguientes envíos no llegan."""
        self.emisor._pasos[:0] = [CodigoFalla.HTTP_5XX] * veces

    def pasa(self, tiempo: dt.timedelta) -> list[str]:
        """Pasa ese tiempo y da una vuelta de cada servicio. Devuelve lo que llegó al teléfono,
        en una línea por mensaje."""
        self.ahora += tiempo
        while self.recalculador.tick(self.ahora):
            pass
        antes = len(self.emisor.enviados)
        self.ahora += MIN
        self.vigente.al_dia(self.ahora)
        self.servicio.tick(self.ahora)
        return [html for html, _ in self.emisor.enviados[antes:]]

    def guardar(self, slug: str, **valores: str) -> None:
        self.ahora += MIN
        self.t.guardar(slug, self.ahora, **valores)

    def decision(self, modelo: str):
        """La decisión de la evaluación vigente de ese producto."""
        registro = self.t.registros(self.ahora)[modelo]
        return self.avisos.decision(registro.id)


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def rocky(request):
    """En PostgreSQL, cada servicio entra con su rol, como en Rocky."""
    if request.param == "memoria":
        t = Tablero()
        yield Rocky(t, RepositorioAvisosMemoria(t.repo))
        return
    pg = crear_motor(t06._url())
    t06._limpiar(pg)
    motores = []

    def con(rol: str):
        motores.append(con_rol(pg, rol))
        return motores[-1]

    try:
        t06._alembic(pg, "upgrade", "head")
        t = Tablero(
            repo=RepositorioPostgres(pg),
            cambios=RepositorioCambiosPostgres(con("oip_lector"), con("oip_config")),
        )
        ingesta, avisos = con("oip_ingesta"), con("oip_avisos")
        yield Rocky(
            t,
            RepositorioAvisosPostgres(avisos),
            base_avisos=RepositorioPostgres(avisos),
            recalculador=Recalculador(
                RepositorioPostgres(ingesta),
                RepositorioCambiosPostgres(ingesta, ingesta),
                nuevo_id=t.ids,
            ),
        )
    finally:
        for motor in motores:
            motor.dispose()
        t06._limpiar(pg)
        pg.dispose()


# --- La regla del aviso ----------------------------------------------------------------------


def test_al_empezar_avisa_la_muy_recomendable_y_deja_las_demas(rocky):
    (mensaje,) = rocky.pasa(MIN)
    assert "T-79A" in mensaje and "Muy recomendable" in mensaje
    assert rocky.decision("T-79A").decision is TipoDecision.INMEDIATO
    assert rocky.decision("T-79B").decision is TipoDecision.RESUMEN
    assert rocky.decision("T-79C").decision is TipoDecision.SOLO_TABLERO


def test_otros_numeros_con_el_mismo_nivel_no_repiten_el_aviso(rocky):
    rocky.pasa(MIN)
    anterior = rocky.t.registros(rocky.ahora)["T-79A"]
    rocky.guardar("categorias", **{DEVOLUCIONES: "7.5"})
    assert rocky.pasa(MIN) == []
    nueva = rocky.t.registros(rocky.ahora)["T-79A"]
    assert nueva.id != anterior.id and nueva.nivel_aviso is Nivel.MUY_RECOMENDABLE
    assert rocky.decision("T-79A").decision is TipoDecision.REPETIDO
    # Ni pasadas las 24 h de "no repetir": sigue siendo la misma lectura.
    rocky.pasa(30 * HORA)
    rocky.guardar("categorias", **{DEVOLUCIONES: "8"})
    assert [m for m in rocky.pasa(MIN) if "T-79A" in m] == []
    assert rocky.decision("T-79A").decision is TipoDecision.REPETIDO


def test_si_sube_de_nivel_avisa_otra_vez(rocky):
    rocky.pasa(MIN)
    rocky.guardar("compra", **{COMPRAR_YA: "70", MUY: "60"})
    mensajes = sorted(rocky.pasa(MIN))
    assert len(mensajes) == 2
    assert any("Comprar ya" in m and "T-79A" in m for m in mensajes)
    assert any("Muy recomendable" in m and "T-79B" in m for m in mensajes)


def test_bajar_y_volver_no_avisa_dos_veces(rocky):
    rocky.pasa(MIN)
    # Pide más: la sierra baja a Recomendable. Luego vuelve a los valores de antes.
    rocky.guardar("compra", **{MUY: "79"})
    assert rocky.pasa(MIN) == []
    assert rocky.decision("T-79A").nivel is Nivel.RECOMENDABLE
    assert rocky.decision("T-79A").decision is TipoDecision.REPETIDO
    c = Configurador(rocky.t.cambios)
    regreso = c.regreso(1, rocky.ahora)
    c.guardar(regreso.activa, regreso.configuracion, rocky.ahora, autor="jesus", restaurada=1)
    assert rocky.pasa(MIN) == []
    assert rocky.decision("T-79A").nivel is Nivel.MUY_RECOMENDABLE
    assert rocky.decision("T-79A").decision is TipoDecision.REPETIDO


def test_lo_que_espera_el_resumen_sale_una_vez_y_con_los_numeros_nuevos(rocky):
    rocky.pasa(MIN)
    rocky.guardar("categorias", **{DEVOLUCIONES: "7.5"})
    rocky.pasa(MIN)
    assert rocky.decision("T-79B").decision is TipoDecision.RESUMEN
    nueva = rocky.t.registros(rocky.ahora)["T-79B"]
    # Son las 09:00 en Tijuana; el siguiente resumen es a las 18:00.
    mensajes = rocky.pasa(9 * HORA + 10 * MIN)
    con_taladro = [m for m in mensajes if "T-79B" in m]
    assert len(con_taladro) == 1 and con_taladro[0].count("T-79B") == 1
    canal = next(c for c in nueva.canales if c.canal is nueva.canal_elegido)
    assert f"${canal.ganancia_total / canal.unidades}" in con_taladro[0]


def test_si_el_aviso_no_llego_la_recalculada_avisa(rocky):
    rocky.fallan(4)
    rocky.pasa(MIN)
    for _ in range(4):  # 1, 5 y 15 minutos: se agotan los reintentos
        rocky.pasa(16 * MIN)
    aviso = rocky.avisos.leer_aviso(rocky.decision("T-79A").aviso)
    assert aviso.no_entregado_en is not None
    rocky.guardar("categorias", **{DEVOLUCIONES: "7.5"})
    (mensaje,) = [m for m in rocky.pasa(MIN) if "T-79A" in m]
    assert "Muy recomendable" in mensaje


def test_si_pierde_el_nivel_dice_que_ya_no_se_recomienda(rocky):
    rocky.pasa(MIN)
    rocky.guardar(
        "compra",
        **{
            COMPRAR_YA: "99",
            MUY: "98",
            RECOMENDABLE: "97",
            "levels__thresholds__VIGILAR__min_real_discount_pct": "96",
        },
    )
    assert rocky.pasa(MIN) == []  # va en el resumen, no aparte (DEC-345 18)
    assert rocky.decision("T-79A").decision is TipoDecision.YA_NO_RECOMENDADO
    (mensaje,) = rocky.pasa(9 * HORA + 10 * MIN)
    assert "T-79A" in mensaje and "Ya no" in mensaje


def test_una_lectura_nueva_sigue_las_reglas_de_siempre(rocky):
    """Tras un recálculo, la siguiente lectura de la tienda es otra evaluación: a las 24 h ya
    puede avisar de nuevo (RN-009 §4.4)."""
    rocky.pasa(MIN)
    rocky.guardar("categorias", **{DEVOLUCIONES: "7.5"})
    rocky.pasa(MIN)
    rocky.pasa(26 * HORA)
    sierra = producto(
        "T-79A", "Sierra circular sintética", "28.00", "129.00", "119.00", al=rocky.ahora
    )
    rocky.t.cargar(sierra[:1], instante=rocky.ahora)
    mensajes = [m for m in rocky.pasa(MIN) if "T-79A" in m]
    assert rocky.decision("T-79A").decision is TipoDecision.INMEDIATO and len(mensajes) == 1


# --- Los valores de avisos -------------------------------------------------------------------


def test_la_hora_del_resumen_cambia_sin_reiniciar(rocky):
    rocky.pasa(MIN)
    rocky.guardar("avisos", alerts__digest_times="10:00")
    mensajes = rocky.pasa(HORA)  # 10:03 en Tijuana
    assert len(mensajes) == 1 and "T-79B" in mensajes[0]


def test_una_version_que_no_sirve_para_avisos_no_los_detiene(caplog):
    t = Tablero()
    rocky = Rocky(t, RepositorioAvisosMemoria(t.repo))
    rocky.vigente.al_dia(AL)
    vieja = dataclasses.replace(configuracion_v3(), contenido=_sin_avisos())
    with caplog.at_level(logging.ERROR, logger="oip.configurable"):
        rocky.vigente.usar(vieja)
    assert "se sigue con la anterior" in caplog.text
    assert len(rocky.pasa(MIN)) == 1


def _sin_avisos():
    from config_tienda_prueba import configuracion_con_sucursales_prueba

    return configuracion_con_sucursales_prueba().contenido


# --- La vuelta de oip-ingesta ----------------------------------------------------------------


def test_la_vuelta_toma_los_valores_primero_y_recalcula_al_final(caplog):
    pasos = []

    def paso(nombre: str, falla: bool = False):
        def correr(ahora: dt.datetime) -> None:
            pasos.append(nombre)
            if falla:
                raise RuntimeError("dato=privado")

        return correr

    vuelta = cli._tick_de_ingesta(
        paso("adquisicion", falla=True),
        paso("busqueda"),
        configuracion=paso("configuracion"),
        recalculo=paso("recalculo"),
    )
    with caplog.at_level(logging.WARNING), pytest.raises(RuntimeError):
        vuelta(AL)
    assert pasos == ["configuracion", "busqueda", "adquisicion", "recalculo"]
    assert "adquisicion (RuntimeError)" in caplog.text and "privado" not in caplog.text


@pytest.mark.parametrize(
    "clase", [RepositorioAdquisicionMemoria, RepositorioAdquisicionPostgres], ids=["mem", "pg"]
)
def test_los_cambios_se_leen_de_la_misma_base_que_la_ingesta(clase):
    t = Tablero(ofertas=())
    if clase is RepositorioAdquisicionMemoria:
        cambios = cli._cambios_sobre(clase(t.repo))
        assert cambios.activa(AL) == t.version
    else:
        motor = crear_motor(make_url("postgresql+psycopg://nadie@127.0.0.1:1/x"))
        cambios = cli._cambios_sobre(clase(motor))
        assert isinstance(cambios, RepositorioCambiosPostgres) and cambios.puede_guardar
        motor.dispose()
    with pytest.raises(TypeError):
        cli._cambios_sobre(object())


def test_oip_ingesta_usa_los_valores_del_tablero_sin_reiniciarse(tmp_path, monkeypatch):
    """``oip ingesta servir`` arranca con el archivo; en su vuelta toma la versión activa de la
    base y vuelve a calcular las ofertas."""
    t = Tablero()
    archivo = tmp_path / "oip-config.yaml"
    archivo.write_text(texto(datos_v4()), "utf-8")
    (tmp_path / "oip_ingesta_token").write_text(TOKEN, "utf-8")
    t.guardar("compra", AL, **{MUY: "60"})
    t.guardar("busqueda", AL + MIN, acquisition__tracking__every_hours="12")
    usadas = []
    original = RecepcionIngesta.usar_configuracion

    def usar(self, configuracion):
        usadas.append(configuracion.acquisition.tracking.every_hours)
        original(self, configuracion)

    monkeypatch.setattr(RecepcionIngesta, "usar_configuracion", usar)
    # En memoria, los cambios del tablero viven en su repositorio; en PostgreSQL, en TAB-32.
    monkeypatch.setattr(cli, "_cambios_sobre", lambda repo: t.cambios)

    def servir(app, host, puerto):
        with TestClient(app):  # al arrancar, la primera vuelta corre en su hilo
            fin = time.monotonic() + 20
            while t.cambios.cambio(3).recalculando and time.monotonic() < fin:
                time.sleep(0.02)

    errores = io.StringIO()
    codigo = cli.main(
        ["ingesta", "servir"],
        errores=errores,
        entorno={
            "OIP_CONFIG": str(archivo),
            "OIP_INGESTA_HOST": "127.0.0.1",
            "OIP_INGESTA_PUERTO": "8481",
            "OIP_INGESTA_TICK_S": "60",
        },
        reloj=lambda: AL + 5 * MIN,
        servir=servir,
        secretos=tmp_path,
        repositorios_ingesta=lambda e, s: (RepositorioAdquisicionMemoria(t.repo), t.repo),
    )
    assert codigo == 0, errores.getvalue()
    assert usadas == [24, 12]  # arranca con el archivo y toma lo del tablero
    assert t.niveles(AL + 6 * MIN)["T-79B"] == "MUY_RECOMENDABLE"


def test_las_ofertas_de_prueba_no_cambian_con_el_reloj():
    """Las cinco ofertas de ``configurable_datos`` son de cinco productos distintos."""
    assert len(OFERTAS) == 5 and configuracion_v4().contenido.schema_version == "4"
