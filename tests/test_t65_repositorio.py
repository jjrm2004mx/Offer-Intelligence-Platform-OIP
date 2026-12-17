"""T65 (65.1): batería de ``RepositorioAdquisicion`` (CTR-25; CMP-64; design.md §7).

La misma batería corre sobre ``RepositorioAdquisicionMemoria`` y
``RepositorioAdquisicionPostgres`` (``@pytest.mark.integracion``: se salta sin
``OIP_TEST_DATABASE_URL``, DEC-233; en Rocky la corre el runbook §1.8). Datos sintéticos, sin red
y sin reloj: todo a instantes explícitos. Ningún comercio se consulta (DEC-194).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import threading
from uuid import UUID

import pytest

import lectura_datos as datos
import test_t06_tester as t06
from oip.adquisicion import (
    Consulta,
    EstadoTrabajo,
    Pausa,
    Resultado,
    SiguienteIntento,
    TipoTrabajo,
    Trabajo,
)
from oip.configuracion import ModoAcceso
from oip.persistencia.adquisicion import (
    AvisoAdquisicion,
    ClaseAvisoAdquisicion,
    ConsultaRegistrada,
    Latido,
    Recibo,
    RepositorioAdquisicion,
    RepositorioAdquisicionMemoria,
    RepositorioAdquisicionPostgres,
    tablas,
)
from oip.persistencia.repositorios import (
    ErrorDeIntegridad,
    RepositorioMemoria,
    RepositorioPostgres,
    crear_motor,
)

T0 = dt.datetime(2026, 12, 16, 18, 0, tzinfo=dt.UTC)  # 10:00 en Tijuana
MIN = dt.timedelta(minutes=1)
HD = "homedepot"
TIJUANA = dt.timezone(dt.timedelta(hours=-8))


def U(n: int) -> UUID:
    return UUID(int=0x6565_0000 + n)


def J(n: int) -> str:
    return str(U(n))


# --- Las dos implementaciones ---------------------------------------------------------------


def _repo_de(param: str, sembrar: bool):
    if param == "memoria":
        base = RepositorioMemoria()
        if sembrar:
            datos.sembrar(base)
        yield RepositorioAdquisicionMemoria(base)
        return
    motor = crear_motor(t06._url())
    t06._limpiar(motor)
    try:
        t06._alembic(motor, "upgrade", "head")
        if sembrar:
            datos.sembrar(RepositorioPostgres(motor))
        yield RepositorioAdquisicionPostgres(motor)
    finally:
        t06._limpiar(motor)
        motor.dispose()


_PARAMS = ["memoria", pytest.param("postgres", marks=pytest.mark.integracion)]


@pytest.fixture(params=_PARAMS)
def repo(request):
    yield from _repo_de(request.param, sembrar=False)


@pytest.fixture(params=_PARAMS)
def repo_con_b(request):
    yield from _repo_de(request.param, sembrar=True)


def _error(funcion, *args, **kwargs) -> str | None:
    with pytest.raises(ErrorDeIntegridad) as error:
        funcion(*args, **kwargs)
    return error.value.restriccion


def _trabajo(n: int, **cambios) -> Trabajo:
    base = Trabajo(
        id=J(n),
        comercio=HD,
        tipo=TipoTrabajo.TRACK,
        objetivo=f"https://www.homedepot.com/p/{n}",
        estado=EstadoTrabajo.PENDIENTE,
        creado_en=T0,
    )
    return dataclasses.replace(base, **cambios)


def _consulta(n: int, trabajo: int, instante: dt.datetime, resultado=Resultado.OK, **cambios):
    base = ConsultaRegistrada(
        id=U(1000 + n),
        trabajo=J(trabajo),
        comercio=HD,
        instante=instante,
        resultado=resultado,
        fase=1,
        duracion_ms=1200,
        modo_acceso=ModoAcceso.BROWSER,
    )
    return dataclasses.replace(base, **cambios)


def _pausa(**cambios) -> Pausa:
    base = Pausa(HD, T0, None, 1, 3, 10)
    return dataclasses.replace(base, **cambios)


def _aviso_pausa(n: int, **cambios) -> AvisoAdquisicion:
    base = AvisoAdquisicion(
        U(2000 + n), ClaseAvisoAdquisicion.PAUSA, T0, HD, escalon=1, bloqueadas=3, total=10
    )
    return dataclasses.replace(base, **cambios)


# --- Cola -----------------------------------------------------------------------------------


def test_las_dos_implementaciones_cumplen_el_protocolo(repo):
    assert isinstance(repo, RepositorioAdquisicion)
    assert "postgresql" not in repr(repo)


def test_un_trabajo_vuelve_como_se_guardo_y_en_utc(repo):
    t = _trabajo(1, creado_en=T0.astimezone(TIJUANA), sucursal="hd-chula-vista")
    repo.crear_trabajos([t])
    leido = repo.leer_trabajo(J(1))
    assert leido == dataclasses.replace(t, creado_en=T0)
    assert leido.creado_en.tzinfo == dt.UTC
    assert leido.prioridad == 20
    assert repo.leer_trabajo(J(2)) is None


def test_un_id_repetido_choca_con_la_clave_y_no_se_guarda_nada(repo):
    repo.crear_trabajos([_trabajo(1)])
    assert _error(repo.crear_trabajos, [_trabajo(2), _trabajo(1)]) == "pk_crawl_job"
    assert repo.leer_trabajo(J(2)) is None  # una transacción: ni el 2


@pytest.mark.parametrize(
    "id_, error",
    [("t1", ValueError), (str(U(0xAB)).upper(), ValueError), (UUID(int=1), TypeError)],
)
def test_el_id_es_el_texto_canonico_de_un_uuid(repo, id_, error):
    with pytest.raises(error):
        repo.crear_trabajos([_trabajo(1, id=id_)])
    with pytest.raises(error):
        repo.leer_trabajo(id_)


@pytest.mark.parametrize(
    "cambios, restriccion",
    [
        ({"estado": EstadoTrabajo.TOMADO}, "ck_crawl_job_tomado_con_instante"),
        ({"tomado_en": T0, "plazo": T0 + MIN}, "ck_crawl_job_tomado_con_instante"),
        (
            {"estado": EstadoTrabajo.TOMADO, "tomado_en": T0},
            "ck_crawl_job_plazo_con_toma",
        ),
        (
            {"estado": EstadoTrabajo.TOMADO, "tomado_en": T0, "plazo": T0},
            "ck_crawl_job_plazo_tras_toma",
        ),
        ({"estado": EstadoTrabajo.REINTENTO}, "ck_crawl_job_reintento_con_instante"),
        ({"intentos": -1}, "ck_crawl_job_attempts_no_negativo"),
    ],
)
def test_los_check_del_trabajo(repo, cambios, restriccion):
    assert _error(repo.crear_trabajos, [_trabajo(1, **cambios)]) == restriccion


def test_un_texto_vacio_se_rechaza_antes_de_escribir(repo):
    with pytest.raises(ValueError, match="crawl_job.target"):
        repo.crear_trabajos([_trabajo(1, objetivo=" ")])
    with pytest.raises(TypeError):
        repo.crear_trabajos([_trabajo(1, creado_en=dt.datetime(2026, 12, 16))])  # noqa: DTZ001


def test_abiertos_y_creados_desde(repo):
    repo.crear_trabajos(
        [
            _trabajo(3, creado_en=T0 - dt.timedelta(days=1)),
            _trabajo(1),
            _trabajo(2, estado=EstadoTrabajo.HECHO, intentos=1),
            _trabajo(4, estado=EstadoTrabajo.FALLIDO, creado_en=T0 - dt.timedelta(days=1)),
        ]
    )
    assert [t.id for t in repo.trabajos_abiertos()] == [J(1), J(3)]
    assert [t.id for t in repo.trabajos_creados_desde(T0)] == [J(1), J(2)]


def test_tomar_sigue_el_orden_de_elegir(repo):
    repo.crear_trabajos(
        [
            _trabajo(1, tipo=TipoTrabajo.DISCOVER, objetivo="tools"),
            _trabajo(2, creado_en=T0 + MIN),  # TRACK más nuevo
            _trabajo(3),  # TRACK más viejo (mismo instante que el DISCOVER)
            _trabajo(4, tipo=TipoTrabajo.REQUEST, creado_en=T0 + 2 * MIN),
            _trabajo(5, tipo=TipoTrabajo.RECHECK, comercio="walmart"),
        ]
    )
    plazo = T0 + 40 * MIN
    orden = []
    while (t := repo.tomar([HD], T0 + 10 * MIN, plazo)) is not None:
        orden.append(t.id)
        assert t.estado is EstadoTrabajo.TOMADO
        assert (t.tomado_en, t.plazo) == (T0 + 10 * MIN, plazo)
    assert orden == [J(4), J(3), J(2), J(1)]  # REQUEST, TRACK viejo, TRACK nuevo, DISCOVER
    assert repo.tomar(["walmart"], T0, plazo).id == J(5)
    assert repo.tomar([], T0, plazo) is None


def test_tomar_respeta_el_turno_del_reintento_y_de_la_creacion(repo):
    repo.crear_trabajos(
        [
            _trabajo(1, estado=EstadoTrabajo.REINTENTO, intentos=1, siguiente_intento_en=T0 + MIN),
            _trabajo(2, creado_en=T0 + 5 * MIN),
        ]
    )
    plazo = T0 + 30 * MIN
    assert repo.tomar([HD], T0, plazo) is None
    assert repo.tomar([HD], T0 + MIN, plazo).id == J(1)  # su turno llegó justo (≤)
    assert repo.tomar([HD], T0 + MIN, plazo) is None
    assert repo.tomar([HD], T0 + 5 * MIN, plazo).id == J(2)


def test_dos_tomas_simultaneas_no_toman_el_mismo_trabajo(repo):
    repo.crear_trabajos([_trabajo(n) for n in range(1, 11)])
    tomados: list[str] = []
    errores: list[BaseException] = []
    barrera = threading.Barrier(8)

    def tomar() -> None:
        try:
            barrera.wait()
            while (t := repo.tomar([HD], T0, T0 + 30 * MIN)) is not None:
                tomados.append(t.id)
        except BaseException as error:  # noqa: BLE001
            errores.append(error)

    hilos = [threading.Thread(target=tomar) for _ in range(8)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()
    assert not errores
    assert sorted(tomados) == sorted(J(n) for n in range(1, 11))  # cada uno una sola vez


def test_cerrar_escribe_la_bitacora_y_el_estado_en_una_transaccion(repo):
    repo.crear_trabajos([_trabajo(1)])
    repo.tomar([HD], T0, T0 + 30 * MIN)
    siguiente = SiguienteIntento(EstadoTrabajo.REINTENTO, T0 + 2 * MIN)
    assert repo.cerrar(0, _consulta(1, 1, T0 + MIN, Resultado.ERROR), siguiente)
    t = repo.leer_trabajo(J(1))
    assert (t.estado, t.intentos, t.siguiente_intento_en) == (
        EstadoTrabajo.REINTENTO,
        1,
        T0 + 2 * MIN,
    )
    assert (t.tomado_en, t.plazo) == (None, None)
    assert repo.consultas(HD, T0, T0 + MIN) == (Consulta(T0 + MIN, Resultado.ERROR),)


def test_cerrar_es_condicional(repo):
    repo.crear_trabajos([_trabajo(1)])
    hecho = SiguienteIntento(EstadoTrabajo.HECHO)
    # Con otros intentos (otro resultado llegó antes): nada.
    assert not repo.cerrar(1, _consulta(1, 1, T0), hecho)
    assert repo.consultas(HD, T0, T0) == ()
    assert repo.cerrar(0, _consulta(2, 1, T0), hecho)
    # Ya cerrado: un resultado repetido no se cuenta dos veces.
    assert not repo.cerrar(1, _consulta(3, 1, T0), hecho)
    assert len(repo.consultas(HD, T0, T0)) == 1
    assert repo.leer_trabajo(J(1)).estado is EstadoTrabajo.HECHO
    # Un trabajo que no existe tampoco escribe.
    assert not repo.cerrar(0, _consulta(4, 9, T0), hecho)


def test_cerrar_con_la_bitacora_invalida_no_cambia_el_trabajo(repo):
    repo.crear_trabajos([_trabajo(1)])
    consulta = _consulta(1, 1, T0, duracion_ms=-1)
    with pytest.raises(ErrorDeIntegridad) as error:
        repo.cerrar(0, consulta, SiguienteIntento(EstadoTrabajo.HECHO))
    assert error.value.restriccion == "ck_crawl_log_duration_ms_no_negativo"
    assert repo.leer_trabajo(J(1)).estado is EstadoTrabajo.PENDIENTE


def test_barrer_reencola_los_tomados_vencidos(repo):
    repo.crear_trabajos([_trabajo(1), _trabajo(2)])
    repo.tomar([HD], T0, T0 + 30 * MIN)
    repo.tomar([HD], T0 + 5 * MIN, T0 + 35 * MIN)
    assert repo.barrer(T0 + 30 * MIN - dt.timedelta(seconds=1)) == 0
    assert repo.barrer(T0 + 30 * MIN) == 1  # el plazo justo ya venció
    uno, dos = repo.leer_trabajo(J(1)), repo.leer_trabajo(J(2))
    assert (uno.estado, uno.tomado_en, uno.plazo, uno.intentos) == (
        EstadoTrabajo.PENDIENTE,
        None,
        None,
        0,
    )
    assert dos.estado is EstadoTrabajo.TOMADO


# --- Bitácora -------------------------------------------------------------------------------


def test_las_consultas_de_un_comercio_entre_dos_instantes(repo):
    repo.crear_trabajos([_trabajo(n) for n in range(1, 5)])
    hecho = SiguienteIntento(EstadoTrabajo.HECHO)
    repo.cerrar(0, _consulta(1, 1, T0 - 60 * MIN), hecho)
    repo.cerrar(0, _consulta(2, 2, T0, Resultado.BLOQUEADA), hecho)
    repo.cerrar(0, _consulta(3, 3, T0 + MIN), hecho)
    repo.cerrar(0, _consulta(4, 4, T0, comercio="walmart"), hecho)
    assert repo.consultas(HD, T0 - 60 * MIN, T0) == (
        Consulta(T0 - 60 * MIN, Resultado.OK),
        Consulta(T0, Resultado.BLOQUEADA),
    )
    assert len(repo.consultas("walmart", T0, T0)) == 1


def test_la_bitacora_no_tiene_donde_guardar_html_cookies_ni_ip():
    assert set(tablas.crawl_log.c.keys()) == {
        "id",
        "crawl_job_id",
        "retailer",
        "at",
        "outcome",
        "duration_ms",
        "phase",
        "access_mode",
        "error_code",
    }
    assert set(tablas.worker_heartbeat.c.keys()) == {"accepted", "phase", "seen_at"}


@pytest.mark.parametrize(
    "cambios, restriccion",
    [
        ({"fase": 3}, "ck_crawl_log_phase_catalogo"),
        ({"duracion_ms": -5}, "ck_crawl_log_duration_ms_no_negativo"),
    ],
)
def test_los_check_de_la_bitacora(repo, cambios, restriccion):
    repo.crear_trabajos([_trabajo(1)])
    consulta = _consulta(1, 1, T0, **cambios)
    assert _error(repo.cerrar, 0, consulta, SiguienteIntento(EstadoTrabajo.HECHO)) == restriccion


# --- Pausas y avisos ------------------------------------------------------------------------


def test_una_pausa_se_guarda_se_autoriza_y_se_reemplaza(repo):
    repo.guardar_pausa(_pausa())
    repo.guardar_pausa(_pausa(comercio="walmart", hasta=T0 + dt.timedelta(hours=24)))
    autorizada = _pausa(autorizada_en=T0 + 20 * MIN, autorizada_por="jesus")
    repo.guardar_pausa(autorizada)
    assert repo.pausas(HD) == (autorizada,)
    assert [p.comercio for p in repo.pausas()] == [HD, "walmart"]


@pytest.mark.parametrize(
    "cambios, restriccion",
    [
        ({"autorizada_en": T0}, "ck_retailer_pause_autorizada_con_quien"),
        (
            {"autorizada_en": T0 - MIN, "autorizada_por": "jesus"},
            "ck_retailer_pause_autorizada_tras_inicio",
        ),
        ({"hasta": T0}, "ck_retailer_pause_hasta_tras_inicio"),
        ({"bloqueadas": 11}, "ck_retailer_pause_bloqueadas_de_total"),
        ({"escalon": 0}, "ck_retailer_pause_step_desde_1"),
    ],
)
def test_los_check_de_la_pausa(repo, cambios, restriccion):
    assert _error(repo.guardar_pausa, _pausa(**cambios)) == restriccion


def test_la_pausa_y_su_aviso_van_en_una_transaccion(repo):
    repo.avisar(_aviso_pausa(1))
    assert _error(repo.guardar_pausa, _pausa(), _aviso_pausa(1)) == "pk_acquisition_notice"
    assert repo.pausas() == ()
    repo.guardar_pausa(_pausa(), _aviso_pausa(2))
    assert len(repo.pausas()) == 1
    assert [a.id for a in repo.avisos()] == [U(2001), U(2002)]


@pytest.mark.parametrize(
    "aviso, restriccion",
    [
        (
            AvisoAdquisicion(U(1), ClaseAvisoAdquisicion.WORKER_CAIDO, T0, HD),
            "ck_acquisition_notice_comercio_pausa_o_alto",  # T77: también DESCUBRIMIENTO_ALTO
        ),
        (
            AvisoAdquisicion(U(1), ClaseAvisoAdquisicion.PAUSA, T0, HD),
            "ck_acquisition_notice_datos_solo_pausa",
        ),
        (
            AvisoAdquisicion(U(1), ClaseAvisoAdquisicion.IDENTIDAD, T0, hasta=T0),
            "ck_acquisition_notice_hasta_solo_pausa",
        ),
        (
            dataclasses.replace(_aviso_pausa(1), bloqueadas=11),
            "ck_acquisition_notice_bloqueadas_de_total",
        ),
    ],
)
def test_los_check_del_aviso(repo, aviso, restriccion):
    assert _error(repo.avisar, aviso) == restriccion


def test_los_avisos_pendientes_se_marcan_una_vez(repo):
    caido = AvisoAdquisicion(U(1), ClaseAvisoAdquisicion.WORKER_CAIDO, T0 + MIN)
    repo.avisar(caido)
    repo.avisar(_aviso_pausa(1, hasta=T0 + dt.timedelta(hours=24)))
    assert [a.clase for a in repo.avisos(pendientes=True)] == [
        ClaseAvisoAdquisicion.PAUSA,
        ClaseAvisoAdquisicion.WORKER_CAIDO,
    ]
    assert repo.avisos(clase=ClaseAvisoAdquisicion.WORKER_CAIDO) == (caido,)
    assert repo.marcar_aviso(U(1), U(99))
    assert not repo.marcar_aviso(U(1), U(98))  # ya lo tomó otro
    assert not repo.marcar_aviso(U(7), U(98))  # no existe
    assert [a.id for a in repo.avisos(pendientes=True)] == [U(2001)]
    assert repo.avisos(clase=ClaseAvisoAdquisicion.WORKER_CAIDO)[0].aviso == U(99)


# --- Latido y recibos -----------------------------------------------------------------------


def test_el_latido_guarda_el_ultimo_aceptado_y_el_ultimo_rechazado(repo):
    assert repo.ultimo_latido(aceptado=True) is None
    repo.latido(Latido(True, 1, T0))
    repo.latido(Latido(False, 2, T0 + MIN))
    repo.latido(Latido(True, 1, T0 + 2 * MIN))
    assert repo.ultimo_latido(aceptado=True) == Latido(True, 1, T0 + 2 * MIN)
    assert repo.ultimo_latido(aceptado=False) == Latido(False, 2, T0 + MIN)
    with pytest.raises(TypeError):
        repo.ultimo_latido(aceptado=1)


def test_los_recibos_de_un_trabajo(repo):
    repo.crear_trabajos([_trabajo(1)])
    rechazo = Recibo(J(1), "b", T0, motivo_rechazo="PRECIO INVÁLIDO")
    cargado = Recibo(J(1), "a", T0, carga=U(500))
    repo.guardar_recibo(rechazo)
    repo.guardar_recibo(cargado)
    assert repo.recibos(J(1)) == (cargado, rechazo)
    assert _error(repo.guardar_recibo, cargado) == "pk_worker_receipt"
    assert (
        _error(repo.guardar_recibo, Recibo(J(9), "a", T0))
        == "fk_worker_receipt_crawl_job_id_crawl_job"
    )


# --- Parte B --------------------------------------------------------------------------------


def test_el_catalogo_sale_de_la_parte_b(repo_con_b):
    catalogo = repo_con_b.catalogo(datos.AL + dt.timedelta(days=30))
    assert catalogo.publicaciones, "la lectura de T38 tiene publicaciones"
    assert all(p.url.startswith("https://") for p in catalogo.publicaciones)
    vistos = [p.ultimo_dato for p in catalogo.publicaciones if p.ultimo_dato is not None]
    assert vistos and all(v.tzinfo is not None for v in vistos)
    # A un instante anterior a todo, no hay nada.
    assert repo_con_b.catalogo(dt.datetime(2000, 1, 1, tzinfo=dt.UTC)).publicaciones == ()


@pytest.mark.integracion
def test_el_catalogo_es_el_mismo_en_memoria_y_en_postgresql():
    ahora = datos.AL + dt.timedelta(days=30)
    memoria = next(_repo_de("memoria", sembrar=True))
    esperado = memoria.catalogo(ahora)
    generador = _repo_de("postgres", sembrar=True)
    postgres = next(generador)
    try:
        assert postgres.catalogo(ahora) == esperado
        assert postgres.catalogo(datos.AL) == memoria.catalogo(datos.AL)
    finally:
        generador.close()
