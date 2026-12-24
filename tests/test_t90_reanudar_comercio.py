"""T90: reanudar desde el tablero un comercio en pausa (CMP-109, CMP-110; CTR-40; DEC-375;
MIG-0017).

El repositorio en memoria y en PostgreSQL **como** ``oip_config``, la migración y la pantalla. Todo
sintético: ningún comercio se consulta (DEC-194).
"""

from __future__ import annotations

import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

import test_migraciones as tm
import test_t06_tester as t06
from configurable_datos import AL, DIA, HORA, MIN, con_rol
from oip.adquisicion.pausas import Pausa, duracion_si_repite
from oip.adquisicion.servicio import ServicioAdquisicion
from oip.configurable.servicio import Configurador
from oip.persistencia.adquisicion import (
    Latido,
    RepositorioAdquisicionMemoria,
    RepositorioAdquisicionPostgres,
)
from oip.persistencia.adquisicion.reanudar import (
    NoSePuedeReanudar,
    RepositorioReanudar,
    RepositorioReanudarMemoria,
    RepositorioReanudarPostgres,
)
from oip.persistencia.repositorios import crear_motor
from oip.web.acceso import Acceso, generar_token, linea_usuario
from oip.web.ajustes import AjustesWeb
from oip.web.app import crear_app
from pantalla import activa
from test_t42_api import ENTORNO, secretos_en
from test_t79_inicio import _llano
from test_t79_lectura import HD, Lado, _config
from test_t79_vistas_configuracion import Pagina

CLAVE = "clave-sintetica-t90"
INICIO = AL - 2 * HORA
PAUSA = Pausa(HD, INICIO, None, 1, 3, 10)


# --- Lo que duraría la siguiente -------------------------------------------------------------


def test_si_repite_dura_lo_que_dice_la_escalera():
    acq = _config().contenido.acquisition
    dura = [
        duracion_si_repite(Pausa(HD, INICIO, None, escalon, 3, 10), fase, acq)
        for fase in (1, 2)
        for escalon in (1, 2, 3)
    ]
    assert dura == [48 * HORA, None, None] * 2


# --- El repositorio --------------------------------------------------------------------------


@pytest.fixture
def pg():
    motor = crear_motor(t06._url())
    t06._limpiar(motor)
    try:
        t06._alembic(motor, "upgrade", "head")
        yield motor
    finally:
        t06._limpiar(motor)
        motor.dispose()


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def lado(request):
    if request.param == "memoria":
        adq = RepositorioAdquisicionMemoria()
        yield SimpleNamespace(adq=adq, reanudar=RepositorioReanudarMemoria(adq))
        return
    pg = request.getfixturevalue("pg")
    escritor = con_rol(pg, "oip_config")
    yield SimpleNamespace(
        adq=RepositorioAdquisicionPostgres(pg), reanudar=RepositorioReanudarPostgres(escritor)
    )
    escritor.dispose()


def test_deja_lo_mismo_que_el_comando(lado):
    assert isinstance(lado.reanudar, RepositorioReanudar) and lado.reanudar.puede_guardar
    lado.adq.guardar_pausa(PAUSA)
    assert lado.reanudar.reanudar(HD, INICIO, "jesus", AL) is True
    por_pantalla = lado.adq.pausas(HD)
    lado.adq.guardar_pausa(PAUSA)
    ServicioAdquisicion(lado.adq, _config().contenido).autorizar(HD, "jesus", AL)
    assert lado.adq.pausas(HD) == por_pantalla
    assert (por_pantalla[0].autorizada_por, por_pantalla[0].autorizada_en) == ("jesus", AL)


def test_la_segunda_vez_no_cambia_quien_ni_cuando(lado):
    lado.adq.guardar_pausa(PAUSA)
    assert lado.reanudar.reanudar(HD, INICIO, "jesus", AL)
    assert not lado.reanudar.reanudar(HD, INICIO, "otro", AL + MIN)
    (pausa,) = lado.adq.pausas(HD)
    assert (pausa.autorizada_por, pausa.autorizada_en) == ("jesus", AL)


@pytest.mark.parametrize(
    ("comercio", "inicio"),
    [(HD, INICIO - MIN), ("walmart", INICIO), (HD, AL - 3 * DIA), (HD, AL + HORA)],
    ids=["otro inicio", "otro comercio", "ya termino sola", "no empieza"],
)
def test_solo_reanuda_la_pausa_que_se_nombro(lado, comercio, inicio):
    pausas = (
        PAUSA,
        Pausa(HD, AL - 3 * DIA, AL - 2 * DIA, 1, 3, 10),
        Pausa(HD, AL + HORA, None, 2, 3, 10),
    )
    for p in pausas:
        lado.adq.guardar_pausa(p)
    antes = lado.adq.pausas()
    assert not lado.reanudar.reanudar(comercio, inicio, "jesus", AL)
    assert lado.adq.pausas() == antes


def test_una_pausa_con_fin_se_puede_adelantar_hasta_su_ultimo_instante(lado):
    lado.adq.guardar_pausa(Pausa(HD, INICIO, AL, 2, 3, 10))
    assert not lado.reanudar.reanudar(HD, INICIO, "jesus", AL)
    assert lado.reanudar.reanudar(HD, INICIO, "jesus", AL - MIN)


def test_sin_permiso_no_reanuda():
    adq = RepositorioAdquisicionMemoria()
    adq.guardar_pausa(PAUSA)
    for repo in (
        RepositorioReanudarMemoria(adq, puede_guardar=False),
        RepositorioReanudarPostgres(None),
    ):
        assert not repo.puede_guardar
        with pytest.raises(NoSePuedeReanudar):
            repo.reanudar(HD, INICIO, "jesus", AL)
    assert adq.pausas() == (PAUSA,)


@pytest.mark.integracion
def test_dos_a_la_vez_autorizan_una_sola_vez(pg):
    adq = RepositorioAdquisicionPostgres(pg)
    adq.guardar_pausa(PAUSA)
    escritor = con_rol(pg, "oip_config")
    repo = RepositorioReanudarPostgres(escritor)
    with ThreadPoolExecutor(2) as hilos:
        hechas = list(hilos.map(lambda q: repo.reanudar(HD, INICIO, q, AL), ("uno", "dos")))
    escritor.dispose()
    assert sorted(hechas) == [False, True]


# --- MIG-0017 --------------------------------------------------------------------------------


def test_0017_solo_da_permisos():
    sentencias = tm._sentencias(tm._sql(command.upgrade, "0016_compras:0017_reanudar_comercio"))
    assert [
        s for s in sentencias if "alembic_version" not in s and s not in ("BEGIN", "COMMIT")
    ] == [
        "GRANT SELECT (retailer, started_at, until, authorized_at),"
        " UPDATE (authorized_at, authorized_by) ON retailer_pause TO oip_config"
    ]


@pytest.mark.integracion
@pytest.mark.parametrize(
    "orden",
    [
        "UPDATE retailer_pause SET until = now()",
        "UPDATE retailer_pause SET started_at = now()",
        "DELETE FROM retailer_pause",
        "INSERT INTO retailer_pause (retailer, started_at, step, blocked, total)"
        " VALUES ('x', now(), 1, 1, 1)",
        "SELECT authorized_by FROM retailer_pause",
        "SELECT * FROM crawl_log",
    ],
)
def test_el_tablero_no_puede_mas_que_autorizar(pg, orden):
    motor = con_rol(pg, "oip_config")
    with pytest.raises(DBAPIError, match="permission denied"), motor.begin() as c:
        c.execute(text(orden))
    motor.dispose()


@pytest.mark.integracion
def test_0017_baja_sin_perder_lo_autorizado(pg):
    adq = RepositorioAdquisicionPostgres(pg)
    adq.guardar_pausa(PAUSA)
    escritor = con_rol(pg, "oip_config")
    assert RepositorioReanudarPostgres(escritor).reanudar(HD, INICIO, "jesus", AL)
    escritor.dispose()
    t06._alembic(pg, "downgrade", "0016_compras")
    permiso = text("SELECT has_any_column_privilege('oip_config', 'retailer_pause', :p)")
    with pg.connect() as c:
        assert not any(c.execute(permiso, {"p": p}).scalar_one() for p in ("SELECT", "UPDATE"))
    assert adq.pausas(HD)[0].autorizada_por == "jesus"


# --- La pantalla -----------------------------------------------------------------------------


class Sitio:
    def __init__(self, directorio, *, puede_guardar=True, entrar=True) -> None:
        self.lado = Lado()
        self.adq = self.lado.adq
        self.token, linea = generar_token("lector")
        secretos_en(directorio, (linea_usuario("jesus", CLAVE), self.token, linea))
        ajustes = AjustesWeb.desde_entorno(ENTORNO)
        reloj = lambda: AL  # noqa: E731
        app = crear_app(
            self.lado.lectura,
            ajustes,
            Acceso.desde_archivos(directorio, ajustes, reloj),
            reloj,
            zona="America/Tijuana",
            configurador=Configurador(self.lado.t.cambios),
            reanudar=RepositorioReanudarMemoria(self.adq, puede_guardar=puede_guardar),
        )
        self.cliente = TestClient(app, follow_redirects=False)
        if entrar:
            r = self.cliente.post("/entrar", data={"usuario": "jesus", "contrasena": CLAVE})
            assert r.status_code == 303

    def abrir(self, ruta: str = "/pausas", estado: int = 200) -> str:
        r = self.cliente.get(ruta)
        assert r.status_code == estado, (ruta, r.status_code, r.text[:300])
        return r.text

    def formulario(self) -> dict[str, list[str]]:
        return Pagina(self.abrir()).formularios["/pausas/reanudar"]

    def enviar(self, formulario, estado: int = 303, **cabeceras):
        r = self.cliente.post("/pausas/reanudar", data=formulario, headers=cabeceras)
        assert r.status_code == estado, (r.status_code, r.text[:300])
        return r


@pytest.fixture
def sitio(tmp_path):
    s = Sitio(tmp_path)
    s.adq.latido(Latido(True, 1, AL - MIN))
    s.adq.guardar_pausa(PAUSA)
    return s


def test_de_inicio_a_reanudado_sin_un_solo_comando(sitio):
    assert 'class="renglon" href="/pausas"' in sitio.abrir("/")
    pagina = sitio.abrir()
    texto = _llano(pagina)
    assert activa(pagina) == "Inicio"
    assert "Home Depot No se consulta hasta que lo reanudes." in texto
    assert "Consultas bloqueadas 3 de 10" in texto and "hace 2 h" in texto
    assert "en los 7 días siguientes a reanudarlo, la pausa será de 48 h." in texto
    assert "apagado" not in texto

    destino = sitio.enviar(sitio.formulario()).headers["location"]
    assert destino == "/pausas?reanudado=homedepot"
    texto = _llano(sitio.abrir(destino))
    assert "Home Depot ya no está en pausa. OIP lo vuelve a consultar en su siguiente" in texto
    assert "Ningún comercio está en pausa" in texto
    assert "está en pausa" not in _llano(sitio.abrir("/"))
    (pausa,) = sitio.adq.pausas(HD)
    assert (pausa.autorizada_por, pausa.autorizada_en) == ("jesus", AL)


def test_un_boton_viejo_no_reanuda_la_pausa_nueva(sitio):
    viejo = sitio.formulario()
    sitio.enviar(viejo)
    otra = Pausa(HD, AL - MIN, AL + 48 * HORA, 2, 4, 10)
    sitio.adq.guardar_pausa(otra)
    texto = _llano(sitio.abrir(sitio.enviar(viejo).headers["location"]))
    assert "Home Depot tiene otra pausa." in texto and "ya no está en pausa" not in texto
    assert "Se reanuda solo el 20 dic 2026, 09:00. Puedes adelantarlo." in texto
    assert "no se consultará hasta que lo reanudes otra vez." in texto
    assert sitio.adq.pausas(HD)[-1] == otra


def test_dice_cuando_se_vuelve_a_consultar(sitio):
    sitio.enviar(sitio.formulario())
    sitio.adq.crear_trabajos([sitio.lado.trabajo(n, AL - HORA) for n in range(8)])
    assert "Hoy ya no le quedan consultas: sigue mañana." in sitio.abrir(
        "/pausas?reanudado=homedepot"
    )


def test_sin_worker_dice_que_falta_la_pc(tmp_path):
    texto = Sitio(tmp_path).abrir("/pausas?reanudado=homedepot")
    assert "cuando tu PC esté encendida y el Worker abierto" in texto


def test_un_comercio_apagado_se_reanuda_pero_no_se_enciende(sitio):
    sitio.adq.guardar_pausa(Pausa("walmart", INICIO, None, 1, 3, 10))
    pagina = sitio.abrir()
    assert _llano(pagina).count("también está apagado") == 1
    assert 'href="/configuracion/comercios"' in pagina
    datos = {"comercio": "walmart", "inicio": INICIO.isoformat()}
    texto = _llano(sitio.abrir(sitio.enviar(datos).headers["location"]))
    assert "Walmart ya no está en pausa." in texto and "siguiente vuelta" not in texto
    assert [p.autorizada_por for p in sitio.adq.pausas()] == [None, "jesus"]


def test_la_seccion_comercios_y_nueva_busqueda_llevan_a_la_pausa(sitio):
    pagina = sitio.abrir("/configuracion/comercios")
    assert "Home Depot está en pausa por bloqueo." in pagina and 'href="/pausas"' in pagina
    assert "en pausa por bloqueo" not in sitio.abrir("/configuracion/compra")
    assert "Puedes reanudarlo desde Inicio." in _frase_en_pausa()


def _frase_en_pausa() -> str:
    from oip.busqueda.alta import ComercioDeHoy, EstadoComercio
    from oip.web.vistas.solicitudes import _frase

    return _frase(ComercioDeHoy(HD, EstadoComercio.EN_PAUSA))


def test_un_token_ve_pero_no_reanuda(tmp_path):
    sitio = Sitio(tmp_path, entrar=False)
    sitio.adq.guardar_pausa(PAUSA)
    datos = {"comercio": HD, "inicio": INICIO.isoformat()}
    sitio.enviar(datos, 403, Authorization=f"Bearer {sitio.token}")
    assert sitio.cliente.post("/pausas/reanudar", data=datos).status_code in (303, 401)
    assert sitio.adq.pausas() == (PAUSA,)


def test_desde_otro_sitio_no_se_reanuda(sitio):
    sitio.enviar(sitio.formulario(), 403, Origin="https://malo.example.com")
    assert sitio.adq.pausas() == (PAUSA,)


def test_sin_permiso_de_guardar_se_ve_sin_boton(tmp_path):
    sitio = Sitio(tmp_path, puede_guardar=False)
    sitio.adq.guardar_pausa(PAUSA)
    pagina = sitio.abrir()
    assert "falta activar el permiso" in pagina and "/pausas/reanudar" not in pagina
    sitio.enviar({"comercio": HD, "inicio": INICIO.isoformat()}, 403)


@pytest.mark.parametrize("inicio", ["", "ayer", "2026-12-18T10:00:00"])
def test_un_formulario_incompleto_no_repite_lo_recibido(sitio, inicio):
    r = sitio.enviar({"comercio": HD, "inicio": inicio}, 400)
    assert "Abre la pantalla de nuevo" in r.text and "ayer" not in r.text
    assert sitio.adq.pausas() == (PAUSA,)


def test_un_codigo_desconocido_no_se_pinta(sitio):
    assert "valor-raro-1" not in sitio.abrir("/pausas?reanudado=valor-raro-1")


def test_el_inicio_va_y_vuelve_con_sus_microsegundos(sitio):
    sitio.enviar(sitio.formulario())
    sitio.adq.guardar_pausa(Pausa(HD, AL - MIN + dt.timedelta(microseconds=123457), None, 2, 3, 10))
    sitio.enviar(sitio.formulario())
    assert all(p.autorizada_en == AL for p in sitio.adq.pausas(HD))
