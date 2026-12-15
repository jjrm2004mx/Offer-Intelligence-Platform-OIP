"""T57 (57.2): batería de ``RepositorioAvisos`` (CTR-18; CMP-53; design.md §10 y §15).

La misma batería corre sobre ``RepositorioAvisosMemoria`` y ``RepositorioAvisosPostgres``
(``@pytest.mark.integracion``: se salta sin ``OIP_TEST_DATABASE_URL``, DEC-233; en Rocky la
corre el runbook §1.8). T57 no tiene escenarios propios (tasks.md): las pruebas cubren el
contrato. Datos sintéticos, sin red y sin reloj: todo a instantes explícitos.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest

import lectura_datos as datos
import test_t06_tester as t06
from oip.avisos.decision import TipoDecision
from oip.avisos.ventana import Lugar, Ventana
from oip.catalogos import Confianza, EstadoDisponibilidad, Nivel, Zona
from oip.configuracion import cargar_configuracion
from oip.persistencia.avisos import (
    Aviso,
    AvisoDeTienda,
    ClaseAviso,
    DecisionGuardada,
    EstadoDeViajeGuardado,
    Intento,
    ReConsultaGuardada,
    RepositorioAvisos,
    RepositorioAvisosMemoria,
    RepositorioAvisosPostgres,
    TipoAvisoDeTienda,
    ViajeGuardado,
)
from oip.persistencia.repositorios import (
    ErrorDeIntegridad,
    RepositorioMemoria,
    RepositorioPostgres,
    crear_motor,
)
from oip.viajes.rutas import MotivoNoIr, Recomendacion

RAIZ = Path(__file__).resolve().parent.parent
CONFIG = cargar_configuracion(RAIZ / "config" / "oip-config.yaml").contenido
D = Decimal
T0 = dt.datetime(2026, 12, 14, 18, 0, tzinfo=dt.UTC)  # 10:00 en Tijuana
MIN = dt.timedelta(minutes=1)
PRODUCTO = UUID(int=0x5700_0001)
CADENA = "tienda-prueba"


def U(n: int) -> UUID:
    return UUID(int=0x5757_0000 + n)


# --- Las dos implementaciones ---------------------------------------------------------------


def _repo_de(param: str, sembrar: bool):
    if param == "memoria":
        base = RepositorioMemoria()
        if sembrar:
            datos.sembrar(base)
        yield RepositorioAvisosMemoria(base)
        return
    motor = crear_motor(t06._url())
    t06._limpiar(motor)
    try:
        t06._alembic(motor, "upgrade", "head")
        if sembrar:
            datos.sembrar(RepositorioPostgres(motor))
        yield RepositorioAvisosPostgres(motor)
    finally:
        t06._limpiar(motor)
        motor.dispose()


_PARAMS = ["memoria", pytest.param("postgres", marks=pytest.mark.integracion)]


@pytest.fixture(params=_PARAMS)
def repo(request):
    yield from _repo_de(request.param, sembrar=False)


@pytest.fixture(params=_PARAMS)
def repo_con_b(request):
    """Con los datos de la lectura (B1, B2, visitas de C9 y C14) en las tablas de la parte B."""
    yield from _repo_de(request.param, sembrar=True)


def _error(repo, funcion, *args, **kwargs) -> str | None:
    with pytest.raises(ErrorDeIntegridad) as error:
        funcion(*args, **kwargs)
    return error.value.restriccion


# --- Datos ----------------------------------------------------------------------------------


def _aviso(n: int, **cambios) -> Aviso:
    return dataclasses.replace(Aviso(U(n), ClaseAviso.INMEDIATO, T0), **cambios)


def _decision(n: int, **cambios) -> DecisionGuardada:
    base = DecisionGuardada(
        evaluacion=U(n),
        producto=PRODUCTO,
        cadena=CADENA,
        decidida_en=T0,
        decision=TipoDecision.INMEDIATO,
        nivel=Nivel.MUY_RECOMENDABLE,
        precio=D("29.00"),
    )
    return dataclasses.replace(base, **cambios)


def _viaje(n: int, **cambios) -> ViajeGuardado:
    base = ViajeGuardado(
        id=U(n),
        calculado_en=T0,
        tiendas=("tp-cv", "tp-02"),
        zona=Zona.ZONA_1,
        km=D("24.6"),
        horas=D("1.5"),
        costo=D("12.30"),
        ganancia_oportunidades=D("85.40"),
        ganancia_viaje=D("73.10"),
        llamar=True,
        id_version_configuracion=1,
    )
    return dataclasses.replace(base, **cambios)


def test_las_dos_implementaciones_cumplen_el_protocolo(repo):
    assert isinstance(repo, RepositorioAvisos)
    assert "postgres" not in repr(repo).lower() or repr(repo) == "RepositorioAvisosPostgres()"


# --- TAB-13 y TAB-14 ------------------------------------------------------------------------


def test_un_aviso_vuelve_como_se_guardo_y_se_reemplaza(repo):
    aviso = _aviso(1, cuerpo="<b>Sierra</b>")
    repo.guardar_aviso(aviso)
    assert repo.leer_aviso(U(1)) == aviso
    entregado = dataclasses.replace(
        aviso, intentos=1, primer_intento=T0 + 2 * MIN, entregado_en=T0 + 2 * MIN
    )
    repo.guardar_aviso(entregado)
    assert repo.leer_aviso(U(1)) == entregado
    assert repo.leer_aviso(U(99)) is None


def test_los_instantes_vuelven_en_utc():
    tijuana = dt.timezone(dt.timedelta(hours=-8))
    repo = RepositorioAvisosMemoria()
    repo.guardar_aviso(_aviso(1, decidido_en=T0.astimezone(tijuana)))
    leido = repo.leer_aviso(U(1)).decidido_en
    assert leido == T0 and leido.utcoffset() == dt.timedelta(0)


def test_el_aviso_y_sus_decisiones_van_en_una_transaccion(repo):
    buena, mala = _decision(10, aviso=U(1)), _decision(11, aviso=U(1), cadena=" ")
    with pytest.raises(ValueError, match="alert_decision.chain"):
        repo.guardar_aviso(_aviso(1), [buena, mala])
    assert repo.leer_aviso(U(1)) is None and repo.decision(U(10)) is None
    # Con una decisión que viola un CHECK en la base, tampoco queda nada.
    otra = _decision(11, aviso=U(1), decision=TipoDecision.REPETIDO)
    assert _error(repo, repo.guardar_aviso, _aviso(1), [buena, otra]) == (
        "ck_alert_decision_aviso_solo_si_avisa"
    )
    assert repo.leer_aviso(U(1)) is None and repo.decision(U(10)) is None
    repo.guardar_aviso(_aviso(1), [buena])
    assert repo.decision(U(10)) == buena


def test_una_decision_se_reemplaza_y_las_pendientes_son_las_no_finales(repo):
    repo.guardar_decision(_decision(3, decision=TipoDecision.EN_ESPERA, decidida_en=T0 + MIN))
    repo.guardar_decision(_decision(2, decision=TipoDecision.NO_AVISA_DISPONIBILIDAD))
    repo.guardar_decision(_decision(1, decision=TipoDecision.EN_ESPERA, decidida_en=T0 + MIN))
    repo.guardar_decision(_decision(4, decision=TipoDecision.SOLO_TABLERO))
    assert [d.evaluacion for d in repo.decisiones_pendientes()] == [U(2), U(1), U(3)]
    # La espera se vuelve a decidir: pasa a ser final y deja de estar pendiente.
    final = _decision(1, decision=TipoDecision.NO_IR, decidida_en=T0 + 5 * MIN)
    repo.guardar_decision(final)
    assert repo.decision(U(1)) == final
    assert [d.evaluacion for d in repo.decisiones_pendientes()] == [U(2), U(3)]


@pytest.mark.parametrize(
    ("cambios", "restriccion"),
    [
        ({"acumulada": True, "decision": TipoDecision.RESUMEN}, "acumulada_solo_inmediata"),
        ({"aviso": U(1), "decision": TipoDecision.SOLO_TABLERO}, "aviso_solo_si_avisa"),
    ],
)
def test_los_check_de_la_decision(repo, cambios, restriccion):
    repo.guardar_aviso(_aviso(1))
    restriccion_violada = _error(repo, repo.guardar_decision, _decision(5, **cambios))
    assert restriccion_violada == f"ck_alert_decision_{restriccion}"


def test_una_decision_con_un_aviso_que_no_existe_choca_con_la_llave(repo):
    assert _error(repo, repo.guardar_decision, _decision(5, aviso=U(77))) == (
        "fk_alert_decision_alert_id_alert"
    )


@pytest.mark.parametrize(
    ("cambios", "restriccion"),
    [
        ({"clase": ClaseAviso.RESUMEN}, "ck_alert_digest_slot_solo_resumen"),
        ({"ranura_resumen": T0}, "ck_alert_digest_slot_solo_resumen"),
        ({"entregado_en": T0, "no_entregado_en": T0}, "ck_alert_entregado_o_no_entregado"),
        ({"primer_intento": T0 - MIN}, "ck_alert_primer_intento_tras_decision"),
        ({"intentos": -1}, "ck_alert_attempts_no_negativo"),
    ],
)
def test_los_check_del_aviso(repo, cambios, restriccion):
    assert _error(repo, repo.guardar_aviso, _aviso(1, **cambios)) == restriccion


def test_un_resumen_por_ranura(repo):
    ranura = T0.replace(hour=16)
    assert not repo.resumen_enviado(ranura)
    repo.guardar_aviso(_aviso(1, clase=ClaseAviso.RESUMEN, ranura_resumen=ranura))
    assert repo.resumen_enviado(ranura)
    assert not repo.resumen_enviado(ranura + dt.timedelta(hours=4))
    otro = _aviso(2, clase=ClaseAviso.RESUMEN, ranura_resumen=ranura)
    assert _error(repo, repo.guardar_aviso, otro) == "uq_alert_digest_slot"


@pytest.mark.parametrize(
    ("cambios", "error", "texto"),
    [
        ({"precio": 29.0}, TypeError, "float"),
        ({"precio": D("29.001")}, ValueError, "decimales"),
        ({"decidida_en": T0.replace(tzinfo=None)}, TypeError, "desfase"),
        ({"cadena": ""}, ValueError, "vacío"),
        ({"producto": "producto"}, TypeError, "UUID"),
    ],
)
def test_un_valor_que_no_cabe_se_rechaza_antes_de_escribir(repo, cambios, error, texto):
    with pytest.raises(error, match=texto) as e:
        repo.guardar_decision(_decision(5, **cambios))
    assert "29.0" not in str(e.value)  # el mensaje no lleva el valor
    assert repo.decision(U(5)) is None


def test_las_lecturas_por_id_verifican_el_tipo(repo):
    for lectura in (repo.decision, repo.leer_aviso, repo.leer_viaje, repo.intentos):
        with pytest.raises(TypeError):
            lectura(str(U(1)))
    with pytest.raises(TypeError):
        repo.ultima_reconsulta(U(1), exitosa=1)
    with pytest.raises(TypeError):
        repo.ventana(T0.replace(tzinfo=None), CONFIG)


# --- TAB-17 ---------------------------------------------------------------------------------


def test_el_intento_y_el_aviso_van_juntos(repo):
    repo.guardar_aviso(_aviso(1))
    fallo = Intento(U(1), T0 + 2 * MIN, ok=False, codigo_error="TIMEOUT")
    al_dia = _aviso(1, intentos=1, primer_intento=T0 + 2 * MIN, proximo_intento=T0 + 3 * MIN)
    repo.guardar_intento(fallo, al_dia)
    assert repo.leer_aviso(U(1)) == al_dia
    # Repetir el intento choca y el aviso no cambia.
    otro = dataclasses.replace(al_dia, intentos=2)
    assert _error(repo, repo.guardar_intento, fallo, otro) == "pk_alert_attempt"
    assert repo.leer_aviso(U(1)) == al_dia
    bien = Intento(U(1), T0 + 3 * MIN, ok=True)
    repo.guardar_intento(bien)
    assert repo.intentos(U(1)) == (fallo, bien)


@pytest.mark.parametrize(
    ("intento", "restriccion"),
    [
        (Intento(U(1), T0, ok=True, codigo_error="X"), "ck_alert_attempt_codigo_solo_si_falla"),
        (Intento(U(1), T0, ok=False), "ck_alert_attempt_codigo_solo_si_falla"),
        (Intento(U(9), T0, ok=True), "fk_alert_attempt_alert_id_alert"),
    ],
)
def test_los_check_del_intento(repo, intento, restriccion):
    repo.guardar_aviso(_aviso(1))
    assert _error(repo, repo.guardar_intento, intento) == restriccion


# --- Último aviso entregado de la clave -----------------------------------------------------


def test_el_ultimo_entregado_de_la_clave(repo):
    hora = dt.timedelta(hours=1)
    # Entregado a T0+2m, con dos sucursales de la clave y una de otra cadena.
    repo.guardar_aviso(
        _aviso(1, entregado_en=T0 + 2 * MIN, primer_intento=T0 + 2 * MIN, intentos=1),
        [
            _decision(12, aviso=U(1), precio=D("27.00")),
            _decision(11, aviso=U(1)),
            _decision(13, aviso=U(1), cadena="otra"),
        ],
    )
    # Uno más nuevo pero no entregado, y un aviso de tienda entregado después.
    repo.guardar_aviso(
        _aviso(2, decidido_en=T0 + hora, no_entregado_en=T0 + hora + 17 * MIN),
        [_decision(14, aviso=U(2), decidida_en=T0 + hora)],
    )
    repo.guardar_aviso(_aviso(3, clase=ClaseAviso.TIENDA, entregado_en=T0 + 2 * hora))
    # Un resumen entregado después de ``instante``.
    repo.guardar_aviso(
        _aviso(
            4,
            clase=ClaseAviso.RESUMEN,
            ranura_resumen=T0 + 3 * hora,
            decidido_en=T0 + 3 * hora,
            entregado_en=T0 + 3 * hora,
        ),
        [_decision(15, aviso=U(4), decision=TipoDecision.RESUMEN, decidida_en=T0 + 3 * hora)],
    )

    assert repo.ultimo_entregado(PRODUCTO, CADENA, instante=T0 + MIN) is None
    aviso, decisiones = repo.ultimo_entregado(PRODUCTO, CADENA, instante=T0 + 2 * hora)
    assert aviso.id == U(1)
    assert [d.evaluacion for d in decisiones] == [U(11), U(12)]
    aviso, decisiones = repo.ultimo_entregado(PRODUCTO, CADENA, instante=T0 + 3 * hora)
    assert aviso.id == U(4) and [d.evaluacion for d in decisiones] == [U(15)]
    assert repo.ultimo_entregado(PRODUCTO, "otra", instante=T0 + hora)[0].id == U(1)
    assert repo.ultimo_entregado(U(1), CADENA, instante=T0 + 3 * hora) is None


# --- La ventana se reconstruye (CMP-50) -----------------------------------------------------


def test_la_ventana_reconstruida_es_la_de_t55_a_cada_instante(repo):
    """Diez inmediatos a las 10:00 llenan la ventana; el undécimo se acumula. Nueve se entregan
    a las 10:02; el décimo falla en 10:02, 10:03, 10:07 y 10:17 y queda no entregado (S-32); a
    las 10:17 se libera el agrupado y se entrega a las 10:18. ``ventana(t)`` da a cada instante
    la misma ``Ventana`` que la máquina pura de T55, aun leyendo todo al final."""
    ventana = Ventana.desde_configuracion(CONFIG)
    assert repo.ventana(T0, CONFIG) == ventana
    fotos: dict[dt.datetime, Ventana] = {}
    avisos: dict[UUID, Aviso] = {}
    t = T0
    for n in range(1, 12):
        ventana, lugar = ventana.decidir(U(n), t)
        if lugar is Lugar.APARTADO:
            avisos[U(n)] = Aviso(U(n), ClaseAviso.INMEDIATO, t)
            repo.guardar_aviso(avisos[U(n)], [_decision(n, aviso=U(n))])
        else:
            assert n == 11
            repo.guardar_decision(_decision(n, acumulada=True))
    fotos[t] = ventana
    assert repo.ventana(t, CONFIG) == ventana

    t = T0 + 2 * MIN
    for n in range(1, 11):
        ventana = ventana.primer_intento(U(n), t)
        if n < 10:
            ventana = ventana.entregado(U(n), t)
            aviso = dataclasses.replace(avisos[U(n)], intentos=1, primer_intento=t, entregado_en=t)
            repo.guardar_intento(Intento(U(n), t, ok=True), aviso)
        else:
            ventana = ventana.fallo(U(n), t)
    fotos[t] = ventana

    def falla(ventana: Ventana, t: dt.datetime, intentos: int) -> Ventana:
        ventana = ventana.fallo(U(10), t) if t != T0 + 2 * MIN else ventana
        siguiente = ventana.aviso(U(10)).proximo_intento(ventana.reintentos)
        terminado = ventana.aviso(U(10)).no_entregado_en
        aviso = dataclasses.replace(
            avisos[U(10)],
            intentos=intentos,
            primer_intento=T0 + 2 * MIN,
            proximo_intento=siguiente,
            no_entregado_en=terminado,
        )
        repo.guardar_intento(Intento(U(10), t, ok=False, codigo_error="HTTP_502"), aviso)
        return ventana

    for intentos, minuto in enumerate((2, 3, 7, 17), start=1):
        t = T0 + minuto * MIN
        ventana = falla(ventana, t, intentos)
        fotos[t] = ventana
    assert ventana.aviso(U(10)).no_entregado_en == T0 + 17 * MIN

    agrupado = U(100)
    ventana, liberado = ventana.liberar_acumulados(t, clave=agrupado)
    assert liberado is not None and liberado.oportunidades == (U(11),)
    repo.guardar_aviso(
        Aviso(agrupado, ClaseAviso.AGRUPADO, t), [_decision(11, acumulada=True, aviso=agrupado)]
    )
    fotos[t] = ventana

    t = T0 + 18 * MIN
    ventana = ventana.primer_intento(agrupado, t).entregado(agrupado, t)
    entregado = Aviso(
        agrupado, ClaseAviso.AGRUPADO, T0 + 17 * MIN, 1, primer_intento=t, entregado_en=t
    )
    repo.guardar_intento(Intento(agrupado, t, ok=True), entregado)
    fotos[t] = ventana

    for instante, foto in fotos.items():
        assert repo.ventana(instante, CONFIG) == foto, instante
    # Entre dos eventos, la ventana es la del evento anterior.
    assert repo.ventana(T0 + 5 * MIN, CONFIG) == fotos[T0 + 3 * MIN]
    assert repo.ventana(T0 + 16 * MIN, CONFIG).acumuladas == fotos[T0].acumuladas
    # La cuenta reconstruida sigue a la máquina (las entregas de 10:02 salen a las 11:02).
    final = repo.ventana(T0 + 2 * dt.timedelta(hours=1), CONFIG)
    assert final == ventana
    assert final.cuenta(T0 + 62 * MIN) == 1  # solo el agrupado de 10:18
    assert final.no_entregadas == (U(10),)


def test_la_ventana_no_cuenta_resumenes_ni_avisos_de_tienda(repo):
    repo.guardar_aviso(_aviso(1, clase=ClaseAviso.RESUMEN, ranura_resumen=T0))
    repo.guardar_aviso(_aviso(2, clase=ClaseAviso.TIENDA))
    repo.guardar_decision(_decision(3, decision=TipoDecision.RESUMEN, aviso=U(1)))
    ventana = repo.ventana(T0 + MIN, CONFIG)
    assert ventana.avisos == () and ventana.acumuladas == ()


# --- TAB-15 y TAB-16 ------------------------------------------------------------------------


def test_viajes_y_estados_de_viaje(repo):
    viaje = _viaje(50)
    repo.guardar_viaje(viaje)
    assert repo.leer_viaje(U(50)) == viaje
    assert _error(repo, repo.guardar_viaje, viaje) == "pk_trip"

    espera = EstadoDeViajeGuardado(
        evaluacion=U(2),
        tienda="tp-cv",
        recomendacion=Recomendacion.EN_ESPERA,
        actualizado_en=T0,
        primera_espera_en=T0,
        espera_hasta=T0 + dt.timedelta(hours=48),
        confianza=Confianza.MEDIA,
    )
    no_ir = EstadoDeViajeGuardado(
        evaluacion=U(1),
        tienda="tp-02",
        recomendacion=Recomendacion.NO_IR,
        actualizado_en=T0,
        motivo=MotivoNoIr.SIN_DISTANCIA,
    )
    repo.guardar_estado_de_viaje(espera)
    repo.guardar_estado_de_viaje(no_ir)
    assert repo.estados_de_viaje() == (no_ir, espera)
    # La espera pasa a IR: se reemplaza.
    ir = dataclasses.replace(
        espera,
        recomendacion=Recomendacion.IR,
        espera_hasta=None,
        viaje=U(50),
        sin_confirmar=True,
        actualizado_en=T0 + dt.timedelta(hours=3),
    )
    repo.guardar_estado_de_viaje(ir)
    assert repo.estados_de_viaje() == (no_ir, ir)


_NO_IR = EstadoDeViajeGuardado(U(1), "tp-cv", Recomendacion.NO_IR, T0, MotivoNoIr.SIN_DISTANCIA)
_IR = EstadoDeViajeGuardado(U(1), "tp-cv", Recomendacion.IR, T0, viaje=U(50))


@pytest.mark.parametrize(
    ("estado", "restriccion"),
    [
        (dataclasses.replace(_IR, viaje=None), "ck_trip_state_viaje_solo_ir"),
        (dataclasses.replace(_NO_IR, viaje=U(50)), "ck_trip_state_viaje_solo_ir"),
        (
            dataclasses.replace(_IR, motivo=MotivoNoIr.CONFIANZA_BAJA),
            "ck_trip_state_motivo_solo_no_ir",
        ),
        (dataclasses.replace(_NO_IR, motivo=None), "ck_trip_state_motivo_solo_no_ir"),
        (dataclasses.replace(_NO_IR, espera_hasta=T0), "ck_trip_state_espera_solo_en_espera"),
        (dataclasses.replace(_IR, viaje=U(51)), "fk_trip_state_trip_id_trip"),
    ],
)
def test_los_check_del_estado_de_viaje(repo, estado, restriccion):
    repo.guardar_viaje(_viaje(50))
    repo.guardar_estado_de_viaje(_IR)
    assert _error(repo, repo.guardar_estado_de_viaje, estado) == restriccion
    assert repo.estados_de_viaje() == (_IR,)


@pytest.mark.parametrize(
    ("cambios", "restriccion"),
    [
        ({"tiendas": ()}, "ck_trip_con_tiendas"),
        ({"km": D("-1")}, "ck_trip_km_y_horas_no_negativos"),
    ],
)
def test_los_check_del_viaje(repo, cambios, restriccion):
    assert _error(repo, repo.guardar_viaje, _viaje(50, **cambios)) == restriccion


def test_el_viaje_guarda_los_montos_a_centavos_sin_redondear():
    repo = RepositorioAvisosMemoria()
    with pytest.raises(ValueError, match=r"trip\.cost"):
        repo.guardar_viaje(_viaje(50, costo=D("12.305")))
    repo.guardar_viaje(_viaje(50, costo=D("12.3")))
    assert str(repo.leer_viaje(U(50)).costo) == "12.30"


# --- TAB-18 ---------------------------------------------------------------------------------


def test_la_ultima_reconsulta_y_la_ultima_exitosa(repo):
    publicacion = U(200)
    assert repo.ultima_reconsulta(publicacion) is None
    exitosa = ReConsultaGuardada(
        U(1), "tp-cv", publicacion, T0, ok=True, estado=EstadoDisponibilidad.LIMITED_STOCK
    )
    fallida = ReConsultaGuardada(U(2), "tp-cv", publicacion, T0 + MIN, ok=False, codigo_error="X")
    otra = ReConsultaGuardada(
        U(3), "tp-cv", U(201), T0 + 2 * MIN, ok=True, estado=EstadoDisponibilidad.IN_STOCK
    )
    for r in (exitosa, fallida, otra):
        repo.guardar_reconsulta(r)
    assert repo.ultima_reconsulta(publicacion) == fallida
    assert repo.ultima_reconsulta(publicacion, exitosa=True) == exitosa
    assert _error(repo, repo.guardar_reconsulta, exitosa) == "pk_availability_check"


@pytest.mark.parametrize(
    "cambios",
    [
        {"ok": True},
        {"ok": False, "estado": EstadoDisponibilidad.IN_STOCK, "codigo_error": "X"},
        {"ok": True, "estado": EstadoDisponibilidad.IN_STOCK, "codigo_error": "X"},
        {"ok": False, "cantidad": 2, "codigo_error": "X"},
    ],
)
def test_una_reconsulta_es_exito_o_falla(repo, cambios):
    r = dataclasses.replace(ReConsultaGuardada(U(1), "tp-cv", U(200), T0, ok=True), **cambios)
    assert _error(repo, repo.guardar_reconsulta, r) == "ck_availability_check_exito_o_falla"


# --- TAB-19 ---------------------------------------------------------------------------------


def test_avisos_de_tienda_uno_abierto_por_tienda_y_tipo(repo):
    precios = AvisoDeTienda("tp-02", TipoAvisoDeTienda.PRECIOS_DISTINTOS, T0)
    sin_distancia = AvisoDeTienda("tp-02", TipoAvisoDeTienda.SIN_DISTANCIA, T0)
    otra = AvisoDeTienda("TP-01", TipoAvisoDeTienda.SIN_DISTANCIA, T0 + MIN)
    for a in (precios, sin_distancia, otra):
        repo.guardar_aviso_de_tienda(a)
    # Orden byte a byte: las mayúsculas antes.
    assert repo.avisos_de_tienda() == (otra, precios, sin_distancia)
    segundo = AvisoDeTienda("tp-02", TipoAvisoDeTienda.PRECIOS_DISTINTOS, T0 + MIN)
    assert _error(repo, repo.guardar_aviso_de_tienda, segundo) == "ux_store_notice_abierto"
    # Se envía y se limpia; después se puede levantar otro.
    repo.guardar_aviso(_aviso(1, clase=ClaseAviso.TIENDA))
    limpio = dataclasses.replace(precios, limpiado_en=T0 + MIN, aviso=U(1))
    repo.guardar_aviso_de_tienda(limpio)
    repo.guardar_aviso_de_tienda(segundo)
    assert repo.avisos_de_tienda() == (otra, limpio, segundo, sin_distancia)
    assert repo.avisos_de_tienda(abiertos=True) == (otra, segundo, sin_distancia)


@pytest.mark.parametrize(
    ("cambios", "restriccion"),
    [
        ({"limpiado_en": T0 - MIN}, "ck_store_notice_limpiado_tras_levantado"),
        ({"aviso": U(9)}, "fk_store_notice_alert_id_alert"),
    ],
)
def test_los_check_del_aviso_de_tienda(repo, cambios, restriccion):
    aviso = AvisoDeTienda("tp-02", TipoAvisoDeTienda.PRECIOS_DISTINTOS, T0, **cambios)
    assert _error(repo, repo.guardar_aviso_de_tienda, aviso) == restriccion


# --- Lecturas de la parte B -----------------------------------------------------------------


def test_las_vigentes_son_las_de_la_parte_b(repo_con_b):
    vigentes = repo_con_b.vigentes_para_avisos(datos.AL)
    assert {r.id for r in vigentes} == {datos.B1, datos.B2}
    despues = repo_con_b.vigentes_para_avisos(datos.AL + dt.timedelta(hours=3))
    assert datos.POSTERIOR in {r.id for r in despues} and datos.B1 not in {r.id for r in despues}
    with pytest.raises(TypeError):
        repo_con_b.vigentes_para_avisos(datos.AL.replace(tzinfo=None))


def test_las_visitas_de_una_tienda_a_un_instante(repo_con_b):
    c9 = repo_con_b.visitas(datos.TIENDA_C9, instante=datos.AL)
    assert [v.resultado.value for v in c9] == [
        "not_found",
        "not_found",
        "found",
        "found",
        "confirmed_by_call",
    ]
    assert [v.visitada_en for v in c9] == sorted(v.visitada_en for v in c9)
    assert all(v.tienda == datos.TIENDA_C9 and v.evaluacion == datos.B2 for v in c9)
    # La de C14 visitada antes pero capturada después de AL no está a AL.
    assert len(repo_con_b.visitas(datos.TIENDA_C14, instante=datos.AL)) == 4
    assert len(repo_con_b.visitas(datos.TIENDA_C14, instante=datos.AL + 2 * MIN * 60)) == 5
    assert repo_con_b.visitas("tp-ninguna", instante=datos.AL) == ()
    with pytest.raises(TypeError):
        repo_con_b.visitas(None, instante=datos.AL)


def test_la_memoria_solo_acepta_un_repositorio_de_memoria_como_base():
    with pytest.raises(TypeError):
        RepositorioAvisosMemoria(base=object())


def test_las_vigentes_ya_no_recomendadas_son_las_reevaluaciones_vigentes(repo_con_b):
    """T59: la fila 1 de design.md §6 necesita las reevaluaciones "ya no recomendada" aunque
    no tengan nivel (no salen en ``vigentes_para_avisos``)."""
    assert repo_con_b.vigentes_ya_no_recomendadas(datos.AL) == ()
    despues = repo_con_b.vigentes_ya_no_recomendadas(datos.AL + dt.timedelta(hours=3))
    assert [r.id for r in despues] == [datos.B1_REEVALUADA]
    assert despues[0].ya_no_recomendado and despues[0].id_evaluacion_anterior == datos.B1
    with pytest.raises(TypeError):
        repo_con_b.vigentes_ya_no_recomendadas(datos.AL.replace(tzinfo=None))


def test_los_avisos_pendientes_a_un_instante_y_por_clase(repo):
    """T59: el servicio reintenta con ellos el resumen y los avisos de tienda."""
    inmediato = _aviso(1)
    tienda = _aviso(2, clase=ClaseAviso.TIENDA, decidido_en=T0 + MIN)
    resumen = _aviso(3, clase=ClaseAviso.RESUMEN, decidido_en=T0 + MIN, ranura_resumen=T0)
    entregado = _aviso(4, clase=ClaseAviso.TIENDA, primer_intento=T0, entregado_en=T0)
    no_entregado = _aviso(5, primer_intento=T0, no_entregado_en=T0 + MIN)
    futuro = _aviso(6, clase=ClaseAviso.TIENDA, decidido_en=T0 + 9 * MIN)
    for a in (futuro, no_entregado, entregado, resumen, tienda, inmediato):
        repo.guardar_aviso(a)
    al = T0 + 5 * MIN
    assert repo.avisos_pendientes(instante=al) == (inmediato, tienda, resumen)
    fuera = (ClaseAviso.RESUMEN, ClaseAviso.TIENDA)
    assert repo.avisos_pendientes(instante=al, clases=fuera) == (tienda, resumen)
    assert repo.avisos_pendientes(instante=T0 + 9 * MIN, clases=[ClaseAviso.TIENDA]) == (
        tienda,
        futuro,
    )
    assert repo.avisos_pendientes(instante=al, clases=()) == ()
    with pytest.raises(TypeError):
        repo.avisos_pendientes(instante=al, clases="TIENDA")
    with pytest.raises(TypeError):
        repo.avisos_pendientes(instante=al.replace(tzinfo=None))


def test_el_aviso_y_su_aviso_de_tienda_van_en_una_transaccion(repo):
    """T59: un mensaje de tienda se guarda con su TAB-19 o no se guarda."""
    mensaje = _aviso(1, clase=ClaseAviso.TIENDA)
    abierto = AvisoDeTienda("tp-02", TipoAvisoDeTienda.PRECIOS_DISTINTOS, T0, aviso=U(1))
    repo.guardar_aviso(mensaje, aviso_de_tienda=abierto)
    assert repo.leer_aviso(U(1)) == mensaje
    assert repo.avisos_de_tienda() == (abierto,)
    # Otro abierto de la misma tienda y tipo choca: tampoco queda el segundo mensaje.
    otro = AvisoDeTienda("tp-02", TipoAvisoDeTienda.PRECIOS_DISTINTOS, T0 + MIN, aviso=U(2))
    error = _error(
        repo, repo.guardar_aviso, _aviso(2, clase=ClaseAviso.TIENDA), aviso_de_tienda=otro
    )
    assert error == "ux_store_notice_abierto"
    assert repo.leer_aviso(U(2)) is None
