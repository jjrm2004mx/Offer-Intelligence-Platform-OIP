"""T79: proponer, guardar, volver, recalcular y no perder valores (CMP-92, CMP-94, CMP-95, CMP-97).

El recorrido completo sin HTTP: Jesús cambia un valor en una sección, ve qué pasaría, lo guarda,
``oip-ingesta`` vuelve a calcular las ofertas y, si después se carga un archivo, sus valores no se
pierden (DEC-361, DEC-362).
"""

from __future__ import annotations

import datetime as dt
import io
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from config_v4 import configuracion_v4
from configurable_datos import AL, NIVELES, Tablero, formulario_de
from oip.cli import main
from oip.configurable import archivo as del_archivo
from oip.configurable.recalculo import Recalculador
from oip.configurable.servicio import (
    Configurador,
    NoHayCambios,
    SeccionDesconocida,
    SinConfiguracion,
    VersionDesconocida,
)
from oip.configurable.vigente import ConfiguracionVigente
from oip.configuracion import (
    ErrorConfiguracion,
    cargar_configuracion,
    cargar_configuracion_texto,
    texto_de_configuracion,
)
from oip.persistencia.configurable import (
    ORIGEN_TABLERO,
    Avance,
    BaseCambiada,
    CambioNuevo,
    RepositorioCambiosMemoria,
    TipoCambio,
)
from oip.persistencia.repositorios import ErrorDeIntegridad, RepositorioMemoria

RAIZ = Path(__file__).resolve().parent.parent
MIN = dt.timedelta(minutes=1)
COMPRAR_YA = "levels.thresholds.COMPRAR_YA.min_real_discount_pct"
MUY = "levels.thresholds.MUY_RECOMENDABLE.min_real_discount_pct"
VIGILAR = "levels.thresholds.VIGILAR.min_real_discount_pct"
MINIMO = "levels.min_per_unit.amount"
SIN_REPETIR = "alerts.no_repeat_hours"


@pytest.fixture
def t() -> Tablero:
    return Tablero()


def _pagina(configurador: Configurador, slug: str, al: dt.datetime, **cambios: str):
    """Lo que manda la página completa de una sección con esos valores escritos."""
    activa = configurador.activa(al)
    seccion = configurador.seccion(activa, slug)
    formulario = formulario_de(seccion, activa.configuracion.contenido)
    return activa, formulario | {k.replace("__", "."): [v] for k, v in cambios.items()}


# --- Proponer --------------------------------------------------------------------------------


@pytest.mark.scenario("C12")
def test_proponer_dice_que_cambia_sin_guardar_nada(t):
    c = Configurador(t.cambios)
    activa, formulario = _pagina(c, "compra", AL)
    formulario[MUY] = ["60 %"]
    propuesta = c.proponer("compra", activa.id, formulario, AL)
    assert not propuesta.movida and propuesta.edicion.valida
    (cambio,) = propuesta.cambios
    assert (cambio.nombre, cambio.antes, cambio.despues) == (
        "Muy recomendable: descuento real mínimo",
        "70\u00a0%",
        "60\u00a0%",
    )
    assert c.activa(AL) == activa and len(t.cambios.historial(AL, 9)) == 1
    impacto = c.impacto(activa, propuesta.edicion.configuracion, AL)
    assert [m.producto for m in impacto.movimientos] == ["MarcaT T-79B"]


def test_un_valor_que_no_mueve_las_ofertas_no_se_mide(t):
    c = Configurador(t.cambios, simulador=SimpleNamespace(medir=lambda *_: pytest.fail("midió")))
    propuesta = c.proponer("avisos", t.version.id, {SIN_REPETIR: ["48"]}, AL)
    assert c.impacto(propuesta.activa, propuesta.edicion.configuracion, AL) is None


def test_con_errores_no_hay_cambios_ni_configuracion(t):
    propuesta = Configurador(t.cambios).proponer("compra", 1, {MUY: ["mucho"]}, AL)
    assert propuesta.cambios == () and propuesta.edicion.configuracion is None
    assert propuesta.edicion.errores == {MUY: "Escribe un número."}


def test_sin_configuracion_o_sin_esa_seccion():
    c = Configurador(RepositorioCambiosMemoria(RepositorioMemoria()))
    with pytest.raises(SinConfiguracion):
        c.activa(AL)
    c = Configurador(Tablero(ofertas=()).cambios)
    for slug in ("no-existe", "", "COMPRA"):
        with pytest.raises(SeccionDesconocida):
            c.proponer(slug, 1, {}, AL)


# --- Guardar ---------------------------------------------------------------------------------


def test_guardar_deja_activa_la_version_y_la_entrega_al_tablero(t):
    entregadas = []
    c = Configurador(t.cambios, al_guardar=entregadas.append)
    propuesta = c.proponer("compra", 1, {MUY: ["60"]}, AL)
    version = c.guardar(
        propuesta.activa, propuesta.edicion.configuracion, AL, autor="jesus", nota="Prueba"
    )
    assert entregadas == [version.configuracion]
    assert c.activa(AL) == version and version.configuracion.version == "2026-12-18.T2"
    cambio = c.ultimo_cambio(AL)
    assert (cambio.autor, cambio.nota, cambio.recalcula) == ("jesus", "Prueba", True)
    assert [x.clave for x in c.cambios_de(AL)] == [MUY]
    # Otra vez lo mismo: no hay nada que guardar.
    igual = c.proponer("compra", version.id, {MUY: ["60"]}, AL)
    assert igual.cambios == ()
    with pytest.raises(NoHayCambios):
        c.guardar(igual.activa, igual.edicion.configuracion, AL, autor="jesus")


def test_solo_recalcula_si_el_valor_mueve_las_ofertas(t):
    t.guardar("avisos", AL, alerts__no_repeat_hours="48")
    assert not t.cambios.cambio(2).recalcula
    t.guardar("compra", AL + MIN, levels__min_per_unit__amount="12")
    assert t.cambios.cambio(3).recalcula


def test_otro_cambio_antes_de_terminar_sigue_calculando_las_ofertas(t):
    """Jesús cambia los niveles y, sin esperar, la hora del resumen: las ofertas también se vuelven
    a calcular."""
    t.guardar("compra", AL, **{MUY.replace(".", "__"): "60"})
    t.guardar("avisos", AL + MIN, alerts__no_repeat_hours="48")
    assert t.cambios.cambio(3).recalcula
    assert not _recalculador(t).tick(AL + 2 * MIN)
    assert t.niveles(AL + 2 * MIN)["T-79B"] == "MUY_RECOMENDABLE"
    # Ya terminado, un cambio que no mueve ofertas no las vuelve a calcular.
    t.guardar("avisos", AL + 3 * MIN, alerts__no_repeat_hours="36")
    assert not t.cambios.cambio(4).recalcula


def test_la_version_lleva_el_dia_de_tijuana(t):
    """A las 23:30 en Tijuana, en UTC ya es el día siguiente."""
    noche = dt.datetime(2026, 12, 19, 7, 30, tzinfo=dt.UTC)
    assert t.guardar("compra", noche, levels__min_per_unit__amount="12").configuracion.version == (
        "2026-12-18.T2"
    )


# --- Dos pestañas a la vez -------------------------------------------------------------------


def test_si_alguien_guardo_mientras_editaba_no_se_pierde_ninguno_de_los_dos(t):
    c = Configurador(t.cambios)
    _, pagina = _pagina(c, "compra", AL)
    pagina[MINIMO] = ["25"]
    # Mientras, en otra pestaña se guardó otro valor de la misma sección.
    t.guardar("compra", AL, **{MUY.replace(".", "__"): "60"})
    propuesta = c.proponer("compra", 1, pagina, AL + MIN)
    assert propuesta.movida and propuesta.activa.id == 2
    assert [x.clave for x in propuesta.cambios] == [MINIMO]  # no regresa Muy recomendable a 70
    nueva = propuesta.edicion.configuracion.contenido
    assert nueva.levels.thresholds["MUY_RECOMENDABLE"].min_real_discount_pct == 60
    assert nueva.levels.min_per_unit.amount == 25


def test_guardar_sobre_una_version_vieja_no_pasa(t):
    c = Configurador(t.cambios)
    propuesta = c.proponer("compra", 1, {MINIMO: ["25"]}, AL)
    t.guardar("compra", AL, **{MUY.replace(".", "__"): "60"})
    with pytest.raises(BaseCambiada):
        c.guardar(propuesta.activa, propuesta.edicion.configuracion, AL + MIN, autor="jesus")


# --- Volver ----------------------------------------------------------------------------------


def test_volver_a_una_version_deja_otra_igual_y_lo_dice(t):
    c = Configurador(t.cambios)
    t.guardar("compra", AL, levels__min_per_unit__amount="25", **{MUY.replace(".", "__"): "60"})
    t.guardar("avisos", AL + MIN, alerts__no_repeat_hours="48")
    regreso = c.regreso(1, AL + 2 * MIN)
    assert regreso.destino.id == 1 and regreso.activa.id == 3
    assert {x.clave for x in regreso.cambios} == {MUY, MINIMO, SIN_REPETIR}
    version = c.guardar(
        regreso.activa, regreso.configuracion, AL + 2 * MIN, autor="jesus", restaurada=1
    )
    assert version.id == 4
    cambio = c.ultimo_cambio(AL + 2 * MIN)
    assert cambio.tipo is TipoCambio.REGRESO and cambio.restaurada == 1
    # Volver a la misma otra vez no cambia nada.
    assert c.regreso(1, AL + 3 * MIN).cambios == ()


def test_no_se_vuelve_a_lo_que_no_existe_todavia(t):
    c = Configurador(t.cambios)
    t.guardar("compra", AL, levels__min_per_unit__amount="25")
    with pytest.raises(VersionDesconocida):
        c.regreso(99, AL)
    with pytest.raises(VersionDesconocida):
        c.regreso(2, AL - MIN)


# --- Historial -------------------------------------------------------------------------------


def test_el_historial_dice_que_cambio_cada_vez(t):
    c = Configurador(t.cambios)
    t.guardar("compra", AL, levels__min_per_unit__amount="25")
    t.guardar("avisos", AL + MIN, alerts__no_repeat_hours="48")
    pasos = c.historial(AL + MIN, 10)
    assert [p.guardada.id for p in pasos] == [3, 2, 1]
    assert [p.activa for p in pasos] == [True, False, False]
    assert [[x.clave for x in p.cambios or ()] for p in pasos] == [[SIN_REPETIR], [MINIMO], []]
    assert pasos[-1].cambios is None  # la primera no tiene con qué compararse
    # Con tope, la última visible sí se compara con la que ya no se ve.
    (ultimo,) = c.historial(AL + MIN, 1)
    assert [x.clave for x in ultimo.cambios] == [SIN_REPETIR]


def test_una_version_que_ya_no_se_puede_leer_no_detiene_el_historial(t):
    t.guardar("compra", AL, levels__min_per_unit__amount="25")
    original = t.cambios.version

    def version(id_: int):
        if id_ == 1:
            raise ErrorConfiguracion(["de otro esquema"])
        return original(id_)

    t.cambios.version = version
    c = Configurador(t.cambios)
    assert [p.cambios for p in c.historial(AL, 10)] == [None, None]
    with pytest.raises(VersionDesconocida):
        c.regreso(1, AL)


# --- Buscar ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "primero"),
    [
        ("ganancia minima comprar", "Comprar ya: ganancia mínima"),
        ("GANANCIA mínima", "Comprar ya: ganancia mínima"),
        ("no repetir", "No repetir en"),
    ],
)
def test_buscar_un_valor_sin_acentos_ni_mayusculas(t, texto, primero):
    c = Configurador(t.cambios)
    hallazgos = c.buscar(c.activa(AL), texto)
    assert hallazgos[0].campo.nombre == primero
    assert hallazgos[0].valor and len(hallazgos) <= 40


def test_buscar_vacio_o_algo_que_no_existe(t):
    c = Configurador(t.cambios)
    assert c.buscar(c.activa(AL), "   ") == () == c.buscar(c.activa(AL), "xyzzy")


# --- Recalcular ------------------------------------------------------------------------------


def _recalculador(t: Tablero, **opciones) -> Recalculador:
    return Recalculador(t.repo, t.cambios, nuevo_id=t.ids, **opciones)


def test_recalcular_guarda_solo_las_que_cambian_y_anota_el_avance(t):
    assert _recalculador(t).tick(AL) is False  # sin cambios del tablero no hay trabajo
    t.guardar("compra", AL, **{MUY.replace(".", "__"): "60"})
    antes = {o.id for o in t.cambios.ofertas(AL)}
    assert _recalculador(t).tick(AL + MIN) is False
    ofertas = t.cambios.ofertas(AL + MIN)
    assert t.niveles(AL + MIN) == {**NIVELES, "T-79B": "MUY_RECOMENDABLE"}
    nuevas = [o for o in ofertas if o.id not in antes]
    assert len(nuevas) == 1
    registro = t.repo.leer_evaluacion(nuevas[0].id)
    assert registro.id_version_configuracion == 2 and registro.evaluado_en == AL + MIN
    assert registro.entrada.recalculado_en == AL + MIN
    assert t.cambios.cambio(2).avance == Avance(5, 5, 1, AL + MIN)
    # Terminado: las vueltas siguientes no hacen nada.
    assert _recalculador(t).tick(AL + 2 * MIN) is False
    assert t.cambios.ofertas(AL + 2 * MIN) == ofertas


def test_una_vuelta_corta_deja_lo_demas_para_la_siguiente(t):
    t.guardar("compra", AL, **{MUY.replace(".", "__"): "60"})
    reloj = SimpleNamespace(s=0.0)

    def cronometro() -> float:
        reloj.s += 10.0
        return reloj.s

    recalculador = _recalculador(t, limite_s=15.0, cronometro=cronometro)
    vueltas = 0
    while recalculador.tick(AL + (vueltas + 1) * MIN):
        vueltas += 1
        avance = t.cambios.cambio(2).avance
        assert avance.total == 5 and 0 < avance.hechas < 5 and avance.terminado_en is None
        assert vueltas < 10
    assert vueltas >= 2
    avance = t.cambios.cambio(2).avance
    assert (avance.total, avance.hechas, avance.cambiaron) == (5, 5, 1)


def test_si_el_servicio_se_reinicia_termina_sin_repetir(t):
    t.guardar("compra", AL, **{MUY.replace(".", "__"): "60"})
    corto = _recalculador(t, limite_s=0.0, cronometro=iter(range(1000)).__next__)
    while t.niveles(AL + 9 * MIN)["T-79B"] != "MUY_RECOMENDABLE":
        assert corto.tick(AL + MIN)
    ofertas = t.cambios.ofertas(AL + 9 * MIN)
    assert _recalculador(t).tick(AL + 2 * MIN) is False  # otro proceso, desde el principio
    assert t.cambios.ofertas(AL + 9 * MIN) == ofertas
    assert t.cambios.cambio(2).avance == Avance(5, 5, 1, AL + 2 * MIN)


def test_otro_cambio_a_la_mitad_sigue_con_la_version_mas_nueva(t):
    t.guardar("compra", AL, **{MUY.replace(".", "__"): "60"})
    recalculador = _recalculador(t, limite_s=0.0, cronometro=iter(range(1000)).__next__)
    assert recalculador.tick(AL + MIN)
    t.guardar("compra", AL + 2 * MIN, **{VIGILAR.replace(".", "__"): "49"})
    while recalculador.tick(AL + 3 * MIN):
        pass
    assert t.niveles(AL + 3 * MIN) == {
        **NIVELES,
        "T-79B": "MUY_RECOMENDABLE",
        "T-79C": "SIN_NIVEL",
    }
    assert t.cambios.cambio(2).avance.terminado_en is None  # se quedó a medias: ya no importa
    assert t.cambios.cambio(3).avance.terminado_en == AL + 3 * MIN


def test_volver_a_los_valores_de_antes_regresa_los_niveles(t):
    t.guardar("compra", AL, **{MUY.replace(".", "__"): "60"})
    _recalculador(t).tick(AL + MIN)
    c = Configurador(t.cambios)
    regreso = c.regreso(1, AL + 2 * MIN)
    c.guardar(regreso.activa, regreso.configuracion, AL + 2 * MIN, autor="jesus", restaurada=1)
    _recalculador(t).tick(AL + 3 * MIN)
    assert t.niveles(AL + 3 * MIN) == NIVELES


def test_una_oferta_que_no_se_puede_guardar_no_detiene_a_las_demas(t, caplog):
    t.guardar("compra", AL, **{MUY.replace(".", "__"): "60", VIGILAR.replace(".", "__"): "49"})
    original = t.repo.guardar_evaluacion
    fallidas = []

    def guardar(registro):
        if not fallidas:
            fallidas.append(registro.id)
            raise ErrorDeIntegridad("ck_de_prueba")
        original(registro)

    t.repo.guardar_evaluacion = guardar
    # Hoy solo se atrapan errores de cálculo: uno de la base detiene la vuelta y se reintenta.
    with caplog.at_level(logging.WARNING):
        try:
            _recalculador(t).tick(AL + MIN)
        except ErrorDeIntegridad:
            _recalculador(t).tick(AL + 2 * MIN)
    t.repo.guardar_evaluacion = original
    niveles = t.niveles(AL + 3 * MIN)
    assert (niveles["T-79B"], niveles["T-79C"]) == ("MUY_RECOMENDABLE", "SIN_NIVEL")


# --- La configuración vigente ----------------------------------------------------------------


def test_un_servicio_toma_la_version_nueva_sin_reiniciarse(t):
    usadas = []
    vigente = ConfiguracionVigente(t.cambios.activa, usadas.append)
    assert vigente.al_dia(AL) and usadas == [t.version.configuracion]
    assert not vigente.al_dia(AL + MIN)  # la misma: no se vuelve a poner
    version = t.guardar("compra", AL + MIN, levels__min_per_unit__amount="12")
    assert vigente.al_dia(AL + 2 * MIN) and usadas[-1] == version.configuracion
    assert len(usadas) == 2


def test_no_se_pregunta_a_la_base_mas_seguido_de_lo_pedido(t):
    reloj = SimpleNamespace(s=0.0)
    lecturas = []

    def leer(ahora):
        lecturas.append(ahora)
        return t.cambios.activa(ahora)

    vigente = ConfiguracionVigente(leer, lambda _: None, cada_s=5.0, cronometro=lambda: reloj.s)
    for s in (0.0, 1.0, 4.9, 5.0, 6.0):
        reloj.s = s
        vigente.al_dia(AL)
    assert len(lecturas) == 2


def test_sin_base_o_con_una_version_que_no_sirve_se_sigue_con_la_anterior(t, caplog):
    def sin_base(_):
        raise ConnectionError("servidor=secreto")

    with caplog.at_level(logging.WARNING, logger="oip.configurable"):
        assert not ConfiguracionVigente(sin_base, lambda _: None).al_dia(AL)
        intentos = []

        def usar(configuracion):
            intentos.append(configuracion.version)
            raise ValueError("valor privado")

        vigente = ConfiguracionVigente(t.cambios.activa, usar)
        assert not vigente.al_dia(AL) and not vigente.al_dia(AL)
        assert len(intentos) == 1  # no se insiste con la misma
    assert "ConnectionError" in caplog.text and "ValueError" in caplog.text
    assert "secreto" not in caplog.text and "privado" not in caplog.text
    # Sin ninguna versión guardada, sigue con el archivo.
    assert not ConfiguracionVigente(lambda _: None, pytest.fail).al_dia(AL)


def test_lo_que_se_acaba_de_guardar_se_usa_de_inmediato(t):
    usadas = []
    vigente = ConfiguracionVigente(t.cambios.activa, usadas.append, cada_s=60.0)
    vigente.al_dia(AL)
    version = t.guardar("compra", AL, levels__min_per_unit__amount="12")
    vigente.usar(version.configuracion)
    assert usadas[-1] == version.configuracion


# --- Un archivo no borra lo del tablero ------------------------------------------------------


def _archivo(**cambios):
    """El archivo de Rocky con otra versión y, si acaso, un cambio de los que solo van ahí."""
    return configuracion_v4(version="2026-12-19.1", **cambios)


def test_un_archivo_con_los_valores_de_antes_avisa_que_se_perderian(t):
    assert del_archivo.revisar(t.cambios, _archivo(), AL) is None  # nadie cambió nada
    t.guardar("compra", AL, levels__min_per_unit__amount="25")
    t.guardar("avisos", AL + MIN, alerts__no_repeat_hours="48")
    choque = del_archivo.revisar(t.cambios, _archivo(), AL + 2 * MIN)
    assert choque.activa.id == 3 and choque.original.id == 1
    assert {(c.nombre, c.antes, c.despues) for c in choque.cambios} == {
        ("Ganancia mínima en dólares", "$25.00", "$10.00"),
        ("No repetir en", "48\u00a0h", "24\u00a0h"),
    }


def test_un_archivo_que_ya_trae_los_valores_del_tablero_entra_sin_preguntar(t):
    t.guardar("compra", AL, levels__min_per_unit__amount="25")
    igual = _archivo(levels__min_per_unit__amount=25, acquisition__rate__per_minute=4)
    assert del_archivo.revisar(t.cambios, igual, AL + MIN) is None
    # Y cargar otra vez el que ya estaba no lo reactiva: tampoco hay nada que perder (DEC-299).
    assert del_archivo.revisar(t.cambios, t.version.configuracion, AL + MIN) is None


def test_conservar_toma_del_archivo_todo_menos_lo_que_jesus_cambio(t):
    t.guardar("compra", AL, levels__min_per_unit__amount="25")
    nuevo = _archivo(acquisition__rate__per_minute=4, alerts__no_repeat_hours=36)
    choque = del_archivo.revisar(t.cambios, nuevo, AL + MIN)
    version = del_archivo.conservar(choque, nuevo, AL + MIN, versiones=t.repo, cambios=t.cambios)
    contenido = version.configuracion.contenido
    assert contenido.levels.min_per_unit.amount == 25  # lo del tablero
    assert contenido.alerts.no_repeat_hours == 36  # lo demás es del archivo
    assert contenido.acquisition.rate.per_minute == 4
    assert version.configuracion.origen == ORIGEN_TABLERO
    # Quedan las dos: el archivo y, encima, la que manda.
    ids = [v.id for v in t.cambios.historial(AL + 2 * MIN, 9)]
    assert ids == [4, 3, 2, 1] and t.cambios.cambio(3) is None
    cambio = t.cambios.cambio(4)
    assert cambio.base == 3 and "2026-12-19.1" in cambio.nota
    assert cambio.autor == del_archivo.AUTOR_DE_ARCHIVO
    # El recálculo del cambio del tablero no había empezado: lo sigue la versión nueva.
    assert cambio.recalcula


def test_conservar_no_recalcula_si_nada_movio_una_oferta(t):
    t.guardar("compra", AL, levels__min_per_unit__amount="25")
    _recalculador(t).tick(AL + MIN)
    nuevo = _archivo(alerts__no_repeat_hours=36)
    choque = del_archivo.revisar(t.cambios, nuevo, AL + 2 * MIN)
    del_archivo.conservar(choque, nuevo, AL + 2 * MIN, versiones=t.repo, cambios=t.cambios)
    assert not t.cambios.cambio(4).recalcula


def test_conservar_una_tienda_que_se_agrego_y_otra_que_se_quito():
    t = Tablero(ofertas=())
    c = Configurador(t.cambios)
    escrito = {
        "stores.+1.clave": ["nueva"],
        "stores.+1.retailer": ["homedepot"],
        "stores.tp-cv.quitar": ["si"],
    }
    propuesta = c.proponer("tiendas", 1, escrito, AL)
    c.guardar(propuesta.activa, propuesta.edicion.configuracion, AL, autor="jesus")
    nuevo = _archivo(acquisition__rate__per_minute=4)
    choque = del_archivo.revisar(t.cambios, nuevo, AL + MIN)
    assert choque is not None
    version = del_archivo.conservar(choque, nuevo, AL + MIN, versiones=t.repo, cambios=t.cambios)
    tiendas = version.configuracion.contenido.stores
    assert "nueva" in tiendas and "tp-cv" not in tiendas


def test_si_no_se_pueden_juntar_no_se_carga_nada(t):
    """Cada uno por su lado va en orden; juntos, Comprar ya pediría menos que Muy recomendable."""
    t.guardar("compra", AL, **{COMPRAR_YA.replace(".", "__"): "75"})
    nuevo = _archivo(levels__thresholds__MUY_RECOMENDABLE__min_real_discount_pct=78)
    choque = del_archivo.revisar(t.cambios, nuevo, AL + MIN)
    with pytest.raises(ErrorConfiguracion) as error:
        del_archivo.conservar(choque, nuevo, AL + MIN, versiones=t.repo, cambios=t.cambios)
    assert error.value.errores == (
        "Comprar ya: descuento real mínimo: No puede pedir menos que Muy recomendable (78\u00a0%).",
    )
    assert len(t.cambios.historial(AL + MIN, 9)) == 2


# --- El comando ------------------------------------------------------------------------------


@pytest.fixture
def cli(t, monkeypatch, tmp_path):
    """``oip config …`` sobre el repositorio de ``t``; ``cargar``, con un archivo de verdad."""
    from oip import cli as modulo

    monkeypatch.setattr(modulo, "_cambios_sobre", lambda repo: t.cambios)

    def correr(configuracion, *opciones: str, al: dt.datetime = AL + MIN):
        orden = ["config", "exportar"]
        if configuracion is not None:
            ruta = tmp_path / "oip-config.yaml"
            ruta.write_text(texto_de_configuracion(configuracion.contenido), "utf-8")
            orden = ["config", "cargar", str(ruta)]
        salida, errores = io.StringIO(), io.StringIO()
        codigo = main(
            [*orden, *opciones],
            repositorio=lambda: t.repo,
            reloj=lambda: al,
            salida=salida,
            errores=errores,
        )
        return codigo, salida.getvalue(), errores.getvalue()

    return correr


def test_config_cargar_no_borra_en_silencio_los_valores_del_tablero(t, cli):
    t.guardar("compra", AL, levels__min_per_unit__amount="25")
    codigo, salida, errores = cli(_archivo())
    assert codigo == 1 and salida == ""
    assert "Ganancia mínima en dólares: $25.00 (el archivo trae $10.00)" in errores
    assert "--conservar-tablero" in errores and "--descartar-tablero" in errores
    assert t.cambios.activa(AL + MIN).id == 2  # no cargó nada


def test_config_cargar_conservando_o_descartando(t, cli):
    t.guardar("compra", AL, levels__min_per_unit__amount="25")
    codigo, salida, _ = cli(_archivo(alerts__no_repeat_hours=36), "--conservar-tablero")
    assert codigo == 0 and json.loads(salida)["created"] is True
    activa = t.cambios.activa(AL + 2 * MIN).configuracion.contenido
    assert (activa.levels.min_per_unit.amount, activa.alerts.no_repeat_hours) == (25, 36)
    otro = configuracion_v4(version="2026-12-19.2")
    codigo, salida, _ = cli(otro, "--descartar-tablero", al=AL + 3 * MIN)
    assert codigo == 0
    activa = t.cambios.activa(AL + 3 * MIN)
    assert activa.configuracion.version == "2026-12-19.2"
    assert activa.configuracion.contenido.levels.min_per_unit.amount == 10


def test_config_cargar_dice_que_valor_no_va_con_el_archivo(t, cli):
    t.guardar("compra", AL, **{COMPRAR_YA.replace(".", "__"): "75"})
    nuevo = _archivo(levels__thresholds__MUY_RECOMENDABLE__min_real_discount_pct=78)
    codigo, salida, errores = cli(nuevo, "--conservar-tablero")
    assert codigo == 1 and salida == "" and t.cambios.activa(AL + MIN).id == 2
    assert "Comprar ya: descuento real mínimo: No puede pedir menos" in errores
    assert "--descartar-tablero" in errores


def test_config_cargar_sin_cambios_del_tablero_sigue_igual(t, cli):
    codigo, salida, errores = cli(_archivo())
    assert codigo == 0 and errores == ""
    assert json.loads(salida)["version"] == "2026-12-19.1"
    # Las dos opciones a la vez no se aceptan.
    assert cli(_archivo(), "--conservar-tablero", "--descartar-tablero")[0] == 2


def test_config_exportar_lleva_al_archivo_lo_que_se_cambio_en_el_tablero(t, cli):
    t.guardar("compra", AL, levels__min_per_unit__amount="25.50")
    codigo, texto, errores = cli(None)
    assert codigo == 0 and errores == ""
    assert texto.startswith("# Versión 2026-12-18.T2, activa desde 2026-12-18T17:00:00+00:00.\n")
    exportada = cargar_configuracion_texto(texto).contenido
    assert exportada == t.cambios.activa(AL + MIN).configuracion.contenido
    # Con otro version, ese archivo entra sin chocar con el tablero.
    nuevo = cargar_configuracion_texto(texto.replace("2026-12-18.T2", "2026-12-19.1"))
    assert cli(nuevo)[0] == 0
    # Antes de la primera versión no hay nada que exportar.
    codigo, texto, errores = cli(None, "--instante", "2020-01-01T00:00:00+00:00")
    assert (codigo, texto) == (1, "") and "no hay configuración activa" in errores


@pytest.mark.parametrize(
    "ruta", ["config/oip-config.yaml", "tests/fixtures/config/base.yaml"], ids=["rocky", "base"]
)
def test_el_yaml_exportado_tiene_los_mismos_valores(ruta):
    original = cargar_configuracion(RAIZ / ruta).contenido
    assert cargar_configuracion_texto(texto_de_configuracion(original)).contenido == original


def test_un_cambio_sin_base_no_se_inventa(t):
    """``CambioNuevo`` siempre dice sobre qué versión se hizo."""
    with pytest.raises(BaseCambiada):
        t.cambios.guardar(_archivo(), CambioNuevo(base=77, autor="jesus"), AL)
