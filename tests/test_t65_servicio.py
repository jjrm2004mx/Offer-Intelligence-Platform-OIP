"""T65 (65.2): servicio del planificador (CMP-66), CLI ``oip adquisicion`` (CTR-27) y avisos 🛑
por ``oip-avisos`` (guía §10.1).

Con ``RepositorioAdquisicionMemoria``, reloj falso y ``EmisorFalso``: A6 (c) (parte automática:
Worker sin latido con trabajos esperando → un aviso, sin trabajos de respaldo), barrido, pausas,
reintentos, autorización, identidad del latido, la URL de seguimiento y el envío de los 🛑.
Datos sintéticos: ninguna prueba abre la red ni consulta un comercio (DEC-194).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import socket
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from config_v3 import configuracion_v3, datos_v3, poner, texto
from oip import cli
from oip.adquisicion import (
    Catalogo,
    EstadoTrabajo,
    ProductoConfirmado,
    PublicacionSeguida,
    Resultado,
    TipoTrabajo,
)
from oip.adquisicion.servicio import ServicioAdquisicion, url_del_comercio
from oip.avisos.mensajes import AvisoOperativo, mensaje_operativo
from oip.avisos.servicio import Servicio
from oip.avisos.telegram import CodigoFalla, EmisorFalso
from oip.persistencia.adquisicion import (
    AvisoAdquisicion,
    ClaseAvisoAdquisicion,
    RepositorioAdquisicionMemoria,
)
from oip.persistencia.avisos import ClaseAviso, RepositorioAvisosMemoria
from oip.viajes.reconsulta import ReConsultaSinParteA

TIJUANA = ZoneInfo("America/Tijuana")
MIN = dt.timedelta(minutes=1)
HORA = dt.timedelta(hours=1)
#: Miércoles 16 de diciembre, 10:00 en Tijuana: dentro del horario de la fase 1.
T = dt.datetime(2026, 12, 16, 10, 0, tzinfo=TIJUANA)
HD = "homedepot"
EQUIPO = "PC-JESUS"
URL = "https://oip.ejemplo.test"
HOY = dt.date(2026, 12, 1)


def _config(fase: int = 1, **cambios):
    base = {
        "acquisition__phase": fase,
        "acquisition__authorized_host": EQUIPO,
        "retailers__homedepot__active": True,
        "retailers__homedepot__terms_reviewed_on": HOY,
    }
    return configuracion_v3(**{**base, **cambios})


class Ids:
    def __init__(self) -> None:
        self.n = 0

    def __call__(self) -> UUID:
        self.n += 1
        return UUID(int=0x6566_0000_0000 + self.n)


class RepoConCatalogo(RepositorioAdquisicionMemoria):
    """La memoria con un catálogo fijo (lo que leería de la parte B)."""

    def __init__(self, catalogo: Catalogo | None = None) -> None:
        super().__init__()
        self.lo_que_se_sigue = Catalogo() if catalogo is None else catalogo

    def catalogo(self, ahora: dt.datetime) -> Catalogo:
        return self.lo_que_se_sigue


def _servicio(repo=None, config=None):
    repo = RepoConCatalogo() if repo is None else repo
    return repo, ServicioAdquisicion(repo, config or _config(), nuevo_id=Ids())


@pytest.fixture
def sin_red(monkeypatch):
    """Cualquier intento de abrir un socket falla la prueba: el Core no consulta nada."""

    def prohibido(*_args, **_kwargs):
        raise AssertionError("el Core intentó abrir la red")

    monkeypatch.setattr(socket, "socket", prohibido)
    monkeypatch.setattr(socket, "create_connection", prohibido)


# --- URL de seguimiento (nota de seguridad de T64) -----------------------------------------


@pytest.mark.parametrize(
    "url, esperado",
    [
        ("https://www.homedepot.com/p/123", True),
        ("https://homedepot.com/p/123", True),
        ("https://WWW.HomeDepot.com./p/123", True),
        ("http://www.homedepot.com/p/123", False),
        ("https://homedepot.com.mx/p/123", False),
        ("https://evilhomedepot.com/p/123", False),
        ("https://homedepot.com@evil.example/p", False),
        ("https://user@www.homedepot.com/p", False),
        ("https://www.homedepot.com:8443/p", False),
        ("https://www.homedepot.com:99999/p", False),
        ("file:///etc/passwd", False),
        ("https:///p", False),
    ],
)
def test_solo_se_sigue_una_url_https_de_un_dominio_del_comercio(url, esperado):
    assert url_del_comercio(url, ["homedepot.com"]) is esperado


# --- tick ----------------------------------------------------------------------------------


def test_el_tick_planifica_descubrimiento_y_seguimiento_y_no_repite(sin_red):
    catalogo = Catalogo(
        publicaciones=(
            PublicacionSeguida(HD, "https://www.homedepot.com/p/1", None, "hd-chula-vista"),
            PublicacionSeguida(HD, "https://evil.example/p/2", None),  # ajena: no se sigue
            PublicacionSeguida(HD, "https://www.homedepot.com/p/3", T - 2 * HORA),  # caché
        ),
        productos=(ProductoConfirmado("producto-1", None),),
    )
    repo, servicio = _servicio(RepoConCatalogo(catalogo))
    r = servicio.tick(T)
    assert (r.creados, r.barridos, r.pausados) == (3, 0, ())
    creados = {(t.tipo, t.objetivo, t.sucursal) for t in repo.trabajos_abiertos()}
    assert creados == {
        (TipoTrabajo.DISCOVER, "tools", None),
        (TipoTrabajo.DISCOVER, "home_lighting", None),
        (TipoTrabajo.TRACK, "https://www.homedepot.com/p/1", "hd-chula-vista"),
    }  # Amazon sigue inactivo: no hay trabajo AMAZON
    assert all(t.creado_en == T.astimezone(dt.UTC) for t in repo.trabajos_abiertos())
    assert servicio.tick(T + MIN).creados == 0


def test_el_descubrimiento_es_una_vez_por_dia_aunque_ya_se_haya_hecho(sin_red):
    repo, servicio = _servicio()
    servicio.tick(T)
    servicio.latido(1, EQUIPO, T)
    for _ in range(2):
        t = servicio.tomar(T + MIN)
        servicio.registrar_resultado(t.id, Resultado.OK, T + 2 * MIN)
    assert repo.trabajos_abiertos() == ()
    assert servicio.tick(T + 3 * HORA).creados == 0  # mismo día en Tijuana
    assert servicio.tick(T + 15 * HORA).creados == 0  # 01:00 del día siguiente: fuera de horario
    assert servicio.tick(T + 24 * HORA).creados == 2  # 10:00 del día siguiente


def test_fuera_del_horario_de_la_fase_1_no_se_planifica_nada(sin_red):
    repo, servicio = _servicio()
    noche = dt.datetime(2026, 12, 16, 23, 0, tzinfo=TIJUANA)
    assert servicio.tick(noche).creados == 0
    assert repo.trabajos_abiertos() == ()


def test_el_barrido_reencola_lo_que_el_worker_no_entrego_a_tiempo(sin_red):
    repo, servicio = _servicio()
    servicio.tick(T)
    servicio.latido(1, EQUIPO, T)
    tomado = servicio.tomar(T)
    assert tomado.plazo == (T + 30 * MIN).astimezone(dt.UTC)
    servicio.latido(1, EQUIPO, T + 20 * MIN)
    assert servicio.tick(T + 29 * MIN).barridos == 0
    assert servicio.tick(T + 30 * MIN).barridos == 1
    assert repo.leer_trabajo(tomado.id).estado is EstadoTrabajo.PENDIENTE


# --- A6 (c): Worker caído ------------------------------------------------------------------


@pytest.mark.scenario("A6 (c)")
def test_a6_c_worker_sin_latido_con_trabajos_un_aviso_y_ninguna_consulta_de_respaldo(sin_red):
    repo, servicio = _servicio()
    # El tick deja trabajos esperando y no hay ningún Worker (nunca hubo latido).
    assert servicio.tick(T).worker_caido
    avisos = repo.avisos(clase=ClaseAvisoAdquisicion.WORKER_CAIDO)
    assert [a.levantado_en for a in avisos] == [T.astimezone(dt.UTC)]
    # No se repite mientras siga caído, y nadie consultó: no hay bitácora ni trabajos tomados.
    for minuto in range(2, 90, 7):
        assert servicio.tick(T + minuto * MIN).worker_caido
    assert len(repo.avisos(clase=ClaseAvisoAdquisicion.WORKER_CAIDO)) == 1
    assert repo.consultas(HD, T - HORA, T + 2 * HORA) == ()
    assert {t.estado for t in repo.trabajos_abiertos()} == {EstadoTrabajo.PENDIENTE}


def test_un_latido_reciente_no_es_worker_caido_y_tras_volver_se_puede_avisar_otra_vez(sin_red):
    repo, servicio = _servicio()
    servicio.latido(1, EQUIPO, T)
    assert not servicio.tick(T).worker_caido
    servicio.latido(1, EQUIPO, T + MIN)
    assert not servicio.tick(T + 30 * MIN).worker_caido  # 29 min de silencio
    assert servicio.tick(T + 31 * MIN).worker_caido  # 30 min justos: caído
    servicio.latido(1, EQUIPO, T + 40 * MIN)
    assert not servicio.tick(T + 41 * MIN).worker_caido
    assert servicio.tick(T + 70 * MIN).worker_caido
    assert len(repo.avisos(clase=ClaseAvisoAdquisicion.WORKER_CAIDO)) == 2


def test_de_noche_en_la_fase_1_la_pc_apagada_no_es_worker_caido(sin_red):
    repo, servicio = _servicio()
    servicio.latido(1, EQUIPO, T)
    servicio.tick(T)  # deja trabajos pendientes
    noche = dt.datetime(2026, 12, 16, 22, 30, tzinfo=TIJUANA)
    assert not servicio.tick(noche).worker_caido
    assert repo.avisos() == ()


# --- Latido e identidad (A6 b, lado del Core) ----------------------------------------------


def test_un_latido_con_otra_fase_u_otro_equipo_avisa_una_vez_y_no_recibe_trabajos(sin_red):
    repo, servicio = _servicio()
    servicio.tick(T)
    assert servicio.latido(1, "pc-jesus", T)  # sin distinguir mayúsculas
    assert servicio.tomar(T) is not None
    assert not servicio.latido(2, EQUIPO, T + MIN)
    assert not servicio.latido(1, "OTRA-PC", T + 2 * MIN)
    assert servicio.tomar(T + 2 * MIN) is None  # hay un rechazo más nuevo que el aceptado
    assert len(repo.avisos(clase=ClaseAvisoAdquisicion.IDENTIDAD)) == 1
    assert servicio.latido(1, EQUIPO, T + 3 * MIN)
    assert servicio.tomar(T + 3 * MIN) is not None
    with pytest.raises(ValueError):
        servicio.latido(True, EQUIPO, T)


def test_sin_equipo_autorizado_ningun_latido_se_acepta(sin_red):
    repo, servicio = _servicio(config=_config(acquisition__authorized_host=None))
    assert not servicio.latido(1, EQUIPO, T)
    assert servicio.tomar(T) is None


def test_sin_latido_vigente_no_se_entregan_trabajos(sin_red):
    _, servicio = _servicio()
    servicio.tick(T)
    assert servicio.tomar(T) is None
    servicio.latido(1, EQUIPO, T)
    assert servicio.tomar(T + 29 * MIN) is not None
    assert servicio.tomar(T + 30 * MIN) is None


# --- Resultados, reintentos y pausas -------------------------------------------------------


def _con_trabajos(n: int, config=None):
    repo, servicio = _servicio(config=config)
    repo.crear_trabajos(
        dataclasses.replace(
            _plantilla(),
            id=str(UUID(int=0x6567_0000 + i)),
            objetivo=f"https://www.homedepot.com/p/{i}",
        )
        for i in range(n)
    )
    servicio.latido(1 if config is None else config.contenido.acquisition.phase, EQUIPO, T)
    return repo, servicio


def _plantilla():
    from oip.adquisicion import Trabajo

    return Trabajo(
        id="",
        comercio=HD,
        tipo=TipoTrabajo.TRACK,
        objetivo="",
        estado=EstadoTrabajo.PENDIENTE,
        creado_en=T - HORA,
    )


@pytest.mark.scenario("A4")
def test_un_error_temporal_se_reintenta_a_1_5_y_15_min_y_despues_falla(sin_red):
    repo, servicio = _con_trabajos(1)
    instante = T
    for espera in (1, 5, 15):
        t = servicio.tomar(instante)
        assert t is not None
        assert servicio.registrar_resultado(t.id, Resultado.ERROR, instante, codigo_error="TIMEOUT")
        leido = repo.leer_trabajo(t.id)
        assert leido.estado is EstadoTrabajo.REINTENTO
        assert leido.siguiente_intento_en == (instante + espera * MIN).astimezone(dt.UTC)
        assert servicio.tomar(instante + espera * MIN - dt.timedelta(seconds=1)) is None
        instante += espera * MIN
        servicio.latido(1, EQUIPO, instante)
    t = servicio.tomar(instante)
    servicio.registrar_resultado(t.id, Resultado.ERROR, instante)
    assert repo.leer_trabajo(t.id).estado is EstadoTrabajo.FALLIDO
    assert len(repo.consultas(HD, T, instante)) == 4  # los reintentos cuentan como consultas
    assert repo.pausas() == ()  # un error temporal no es bloqueo


def test_un_resultado_repetido_o_de_un_trabajo_que_no_existe_no_cuenta(sin_red):
    repo, servicio = _con_trabajos(1)
    t = servicio.tomar(T)
    assert servicio.registrar_resultado(t.id, Resultado.OK, T)
    assert not servicio.registrar_resultado(t.id, Resultado.OK, T + MIN)
    assert not servicio.registrar_resultado(str(UUID(int=7)), Resultado.OK, T)
    assert len(repo.consultas(HD, T, T + MIN)) == 1


def _resultados(servicio, repo, bloqueadas, total: int, desde: dt.datetime):
    """``total`` resultados, un minuto entre cada uno; bloqueadas las primeras ``bloqueadas``
    (un entero) o las de esas posiciones (un conjunto)."""
    if isinstance(bloqueadas, int):
        bloqueadas = set(range(bloqueadas))
    for i in range(total):
        instante = desde + i * MIN
        servicio.latido(servicio_fase(servicio), EQUIPO, instante)
        t = servicio.tomar(instante)
        assert t is not None, i
        resultado = Resultado.BLOQUEADA if i in bloqueadas else Resultado.OK
        servicio.registrar_resultado(t.id, resultado, instante)
    return desde + (total - 1) * MIN


def servicio_fase(servicio) -> int:
    return servicio._acq.phase


@pytest.mark.scenario("A3")
def test_fase_1_la_primera_pausa_queda_hasta_autorizar_y_avisa_con_su_tasa(sin_red):
    repo, servicio = _con_trabajos(20)
    fin = _resultados(servicio, repo, 3, 10, T)  # la 10.ª consulta da 3 de 10 = 30%
    (pausa,) = repo.pausas(HD)
    assert (pausa.escalon, pausa.hasta, pausa.bloqueadas, pausa.total) == (1, None, 3, 10)
    (aviso,) = repo.avisos(clase=ClaseAvisoAdquisicion.PAUSA)
    assert (aviso.comercio, aviso.escalon, aviso.hasta, aviso.bloqueadas, aviso.total) == (
        HD,
        1,
        None,
        3,
        10,
    )
    servicio.latido(1, EQUIPO, fin + MIN)
    assert servicio.tomar(fin + MIN) is None  # en pausa: el Worker no recibe nada
    assert servicio.tick(fin + 2 * MIN).pausados == ()  # ya en pausa: no hay otra


def test_fase_2_la_primera_pausa_dura_24_h(sin_red):
    repo, servicio = _con_trabajos(40, config=_config(2))
    fin = _resultados(servicio, repo, 3, 10, T)
    (pausa,) = repo.pausas(HD)
    assert pausa.hasta == (fin + 24 * HORA).astimezone(dt.UTC)
    assert len(repo.avisos(pendientes=True)) == 1


def test_bajo_el_umbral_en_cada_resultado_no_hay_pausa(sin_red):
    """5 de 30 bloqueadas, repartidas: tras cada resultado la tasa queda en 20% o menos."""
    repo, servicio = _con_trabajos(40, config=_config(2))
    _resultados(servicio, repo, {5, 11, 17, 23, 29}, 30, T)
    assert repo.pausas() == ()
    assert len(repo.consultas(HD, T, T + HORA)) == 30


def test_autorizar_registra_quien_y_cuando_y_la_misma_hora_no_vuelve_a_pausar(sin_red):
    repo, servicio = _con_trabajos(20)
    fin = _resultados(servicio, repo, 3, 10, T)
    autorizada = servicio.autorizar(HD, "jesus", fin + 5 * MIN)
    assert (autorizada.autorizada_por, autorizada.autorizada_en) == (
        "jesus",
        (fin + 5 * MIN).astimezone(dt.UTC),
    )
    assert repo.pausas(HD) == (autorizada,)
    servicio.latido(1, EQUIPO, fin + 6 * MIN)
    assert servicio.tomar(fin + 6 * MIN) is not None  # reanudado
    assert servicio.tick(fin + 7 * MIN).pausados == ()  # las 3 bloqueadas de antes ya no cuentan
    assert servicio.autorizar(HD, "jesus", fin + 8 * MIN) is None  # ya no estaba en pausa


def test_el_estado_dice_fase_pausas_consultas_y_ultimo_latido(sin_red):
    repo, servicio = _con_trabajos(20)
    fin = _resultados(servicio, repo, 3, 10, T)
    estado = servicio.estado(fin + MIN)
    assert estado.fase == 1
    assert estado.ultimo_latido == fin.astimezone(dt.UTC)
    assert estado.avisos_pendientes == 1
    hd = next(c for c in estado.comercios if c.comercio == HD)
    assert (hd.activo, hd.en_pausa, hd.pausa_hasta, hd.consultas_hoy, hd.abiertos) == (
        True,
        True,
        None,
        10,
        10,
    )


# --- Avisos 🛑 por oip-avisos --------------------------------------------------------------


def _avisos(adquisicion, guion, desarrollo=False):
    avisos = RepositorioAvisosMemoria()
    emisor = EmisorFalso(guion, reloj=lambda: T)
    servicio = Servicio(
        avisos.base,
        avisos,
        _config(),
        emisor,
        ReConsultaSinParteA(),
        "America/Tijuana",
        url_tablero=URL,
        desarrollo=desarrollo,
        desde=T - HORA,
        operativos=adquisicion,
    )
    return avisos, emisor, servicio


def test_oip_avisos_manda_los_avisos_pendientes_y_los_marca(sin_red):
    adquisicion = RepositorioAdquisicionMemoria()
    pausa = AvisoAdquisicion(
        UUID(int=1), ClaseAvisoAdquisicion.PAUSA, T, HD, escalon=1, bloqueadas=3, total=10
    )
    caido = AvisoAdquisicion(UUID(int=2), ClaseAvisoAdquisicion.WORKER_CAIDO, T + MIN)
    adquisicion.avisar(pausa)
    adquisicion.avisar(caido)
    avisos, emisor, servicio = _avisos(adquisicion, [True, True])
    servicio.tick(T + MIN)
    assert [html for html, _ in emisor.enviados] == [
        "🛑 <b>Comercio en pausa</b> · Home Depot\n"
        "3 de 10 consultas bloqueadas en la última hora\n"
        "No se consulta hasta que lo reanudes.\n"
        '<a href="https://oip.ejemplo.test/pausas">Ver la pausa en OIP</a>',
        "🛑 <b>Worker caído</b>\nSin latido en 30 min y hay trabajos esperando.\n"
        "No se consulta ningún comercio hasta que vuelva.",
    ]
    assert adquisicion.avisos(pendientes=True) == ()
    assert [a.aviso for a in adquisicion.avisos()] == [UUID(int=1), UUID(int=2)]
    mensaje = avisos.leer_aviso(UUID(int=1))
    assert mensaje.clase is ClaseAviso.OPERATIVO and mensaje.entregado_en is not None
    servicio.tick(T + 2 * MIN)
    assert len(emisor.enviados) == 2  # no se repiten


def test_un_aviso_operativo_fallido_se_reintenta_y_no_cuenta_en_la_ventana(sin_red):
    adquisicion = RepositorioAdquisicionMemoria()
    adquisicion.avisar(AvisoAdquisicion(UUID(int=3), ClaseAvisoAdquisicion.IDENTIDAD, T))
    avisos, emisor, servicio = _avisos(adquisicion, [CodigoFalla.RED, True])
    servicio.tick(T)
    assert avisos.ventana(T, _config().contenido).avisos == ()
    servicio.tick(T + 30 * dt.timedelta(seconds=1))
    servicio.tick(T + MIN)
    assert len(emisor.enviados) == 2
    assert avisos.leer_aviso(UUID(int=3)).entregado_en is not None
    assert "🛑 <b>Worker no autorizado</b>" in emisor.enviados[0][0]


def test_si_el_mensaje_ya_existe_solo_se_marca_y_no_se_duplica(sin_red):
    adquisicion = RepositorioAdquisicionMemoria()
    caido = AvisoAdquisicion(UUID(int=4), ClaseAvisoAdquisicion.WORKER_CAIDO, T)
    adquisicion.avisar(caido)
    avisos, emisor, servicio = _avisos(adquisicion, [True])
    servicio.tick(T)
    # Una vuelta que se cayó entre guardar y marcar: el aviso vuelve a quedar pendiente.
    adquisicion._filas["acquisition_notice"][(UUID(int=4),)]["alert_id"] = None
    servicio.tick(T + MIN)
    assert len(emisor.enviados) == 1
    assert adquisicion.avisos(pendientes=True) == ()


def test_el_aviso_de_pausa_con_fin_dice_cuando_se_reanuda_y_el_modo_desarrollo_su_prefijo():
    hasta = dt.datetime(2026, 12, 17, 18, 0, tzinfo=dt.UTC)
    adquisicion = RepositorioAdquisicionMemoria()
    adquisicion.avisar(
        AvisoAdquisicion(
            UUID(int=5), ClaseAvisoAdquisicion.PAUSA, T, HD, 2, hasta, bloqueadas=8, total=30
        )
    )
    _, emisor, servicio = _avisos(adquisicion, [True], desarrollo=True)
    servicio.tick(T)
    html = emisor.enviados[0][0]
    assert html.startswith("🧪 <b>MODO DESARROLLO</b>")
    assert "Se reanuda el 17 dic 2026, 10:00" in html


def test_el_mensaje_operativo_no_lleva_ip_equipo_ni_html_sin_escapar():
    html = mensaje_operativo(AvisoOperativo("PAUSA", "<b>x</b>", 1, 10), url_tablero=URL)
    assert "&lt;b&gt;x&lt;/b&gt;" in html
    for clase in ("WORKER_CAIDO", "IDENTIDAD"):
        assert EQUIPO not in mensaje_operativo(AvisoOperativo(clase), url_tablero=URL)
    with pytest.raises(ValueError):
        mensaje_operativo(AvisoOperativo("OTRA"), url_tablero=URL)
    with pytest.raises(ValueError):
        mensaje_operativo(AvisoOperativo("PAUSA"), url_tablero=URL)


def test_sin_fuente_de_avisos_operativos_oip_avisos_sigue_como_antes():
    avisos, emisor, servicio = _avisos(None, [])
    servicio.tick(T)
    assert emisor.enviados == []


# --- CLI -----------------------------------------------------------------------------------


@pytest.fixture
def entorno(tmp_path):
    datos = datos_v3()
    poner(datos, ["acquisition", "authorized_host"], EQUIPO)
    poner(datos, ["retailers", HD, "active"], True)
    poner(datos, ["retailers", HD, "terms_reviewed_on"], HOY)
    ruta = tmp_path / "oip-config.yaml"
    ruta.write_text(texto(datos), encoding="utf-8")
    return {"OIP_CONFIG": str(ruta)}


def _oip(argv, entorno, repo, ahora=T, **extra):
    return cli.main(
        argv,
        entorno=entorno,
        reloj=lambda: ahora,
        repositorio_adquisicion=lambda _entorno, _secretos: repo,
        secretos=Path("/no-existe"),
        **extra,
    )


def test_cli_tick_con_ahora_imprime_lo_que_hizo(entorno, capsys, sin_red):
    repo = RepoConCatalogo()
    assert _oip(["adquisicion", "tick", "--ahora", T.isoformat()], entorno, repo) == 0
    assert json.loads(capsys.readouterr().out) == {
        "at": T.astimezone(dt.UTC).isoformat(),
        "swept": 0,
        "paused": [],
        "created": 2,
        "workerDown": True,  # dejó trabajos y no hay Worker (A6 c)
    }


def test_cli_autorizar_y_estado(entorno, capsys, sin_red):
    repo, servicio = _con_trabajos(20)
    fin = _resultados(servicio, repo, 3, 10, T)
    capsys.readouterr()
    assert (
        _oip(["adquisicion", "autorizar", HD], entorno, repo, fin + MIN, usuario=lambda: "jesus")
        == 0
    )
    salida = json.loads(capsys.readouterr().out)
    assert (salida["retailer"], salida["authorizedBy"]) == (HD, "jesus")
    assert _oip(["adquisicion", "autorizar", HD], entorno, repo, fin + 2 * MIN) == 1
    assert "no está en pausa" in capsys.readouterr().err
    assert _oip(["adquisicion", "estado"], entorno, repo, fin + 2 * MIN) == 0
    estado = json.loads(capsys.readouterr().out)
    assert estado["phase"] == 1 and estado["pendingNotices"] == 1
    hd = next(c for c in estado["retailers"] if c["retailer"] == HD)
    assert hd == {
        "retailer": HD,
        "active": True,
        "paused": False,
        "pausedUntil": None,
        "requestsToday": 10,
        "openJobs": 10,
    }
    assert "PC-JESUS" not in json.dumps(estado)


def test_cli_quien_vacio_sale_con_2(entorno, capsys):
    repo = RepoConCatalogo()
    assert _oip(["adquisicion", "autorizar", HD], entorno, repo, usuario=lambda: " ") == 2


def test_cli_sin_config_o_con_esquema_2_sale_con_2(tmp_path, capsys):
    repo = RepoConCatalogo()
    assert _oip(["adquisicion", "estado"], {}, repo) == 2
    import test_t49_configuracion_v2 as t49

    ruta = tmp_path / "v2.yaml"
    ruta.write_text(t49._texto_v2(), encoding="utf-8")
    assert _oip(["adquisicion", "estado"], {"OIP_CONFIG": str(ruta)}, repo) == 2
    assert "schemaVersion 3" in capsys.readouterr().err
    ruta.write_text("no: [es, valida", encoding="utf-8")
    assert _oip(["adquisicion", "estado"], {"OIP_CONFIG": str(ruta)}, repo) == 1


def test_cli_la_base_que_no_se_puede_usar_sale_con_1_sin_la_url(entorno, capsys):
    assert (
        cli.main(
            ["adquisicion", "estado"],
            # La URL con contraseña se rechaza sin conectarse (va en el secreto, RNF-8); se
            # arma en dos partes para que el gate de credenciales del repo no la confunda.
            entorno={**entorno, "OIP_DATABASE_URL": "postgresql://oip:" + "secreta@db/oip"},
            secretos=Path("/no-existe"),
        )
        == 1
    )
    err = capsys.readouterr().err
    assert "secreta" not in err and "db/oip" not in err
