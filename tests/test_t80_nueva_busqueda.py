"""T80: pedir la búsqueda de un cliente desde el tablero (CMP-98 a CMP-100; CTR-37; DEC-364).

La revisión de lo escrito, el repositorio que la guarda (en memoria y en PostgreSQL **como**
``oip_config``), MIG-0014 y la pantalla, llenada como lo haría el navegador (``Pagina`` de T79).
Todo sintético: ningún comercio se consulta (DEC-194).
"""

from __future__ import annotations

import datetime as dt
import re
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import text

import test_migraciones as tm
import test_t06_tester as t06
import test_t73_servicio as s
import test_t75_request as t75
from oip.busqueda.alta import Escrito, comercios_de_hoy, revisar
from oip.busqueda.modelos import EstadoComercio, item_de
from oip.configurable.servicio import Configurador
from oip.persistencia.busqueda import EstadoBusqueda
from oip.persistencia.busqueda.alta import (
    NoSePuedePedir,
    RepositorioAltas,
    RepositorioAltasMemoria,
    RepositorioAltasPostgres,
    SolicitudNueva,
)
from oip.persistencia.configurable import RepositorioCambiosMemoria
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from oip.persistencia.repositorios import crear_motor
from oip.web.acceso import Acceso, generar_token, linea_usuario
from oip.web.ajustes import AjustesWeb
from oip.web.app import crear_app
from test_t42_api import ENTORNO, secretos_en
from test_t79_vistas_configuracion import Pagina

TIJUANA = ZoneInfo("America/Tijuana")
T, MIN = s.T, s.MIN
DIA = T.astimezone(TIJUANA).date()
HD = "homedepot"
MODELO, GTIN = "3697-27", s.GTIN
CLAVE = "clave-sintetica-t80"
BIEN = Escrito(articulos=(MODELO,), alias="Cliente T80", estados=("new",))


def _config(tope: int = 8, **cambios):
    """Solo Home Depot, por el servicio externo, con ``tope`` consultas al día."""
    return t75._config_t75(
        **{
            "acquisition__tracking__sources": {
                HD: {"via": "serpapi", "daily_cap": tope, "store_codes": ["1034"]}
            },
            f"retailers__{s.TP}__active": False,
            f"retailers__{s.TP2}__active": False,
            **cambios,
        }
    )


CFG = _config().contenido


def _revisar(**cambios):
    import dataclasses

    return revisar(dataclasses.replace(BIEN, **cambios), CFG, TIJUANA, DIA)


# --- Lo escrito ------------------------------------------------------------------------------


def test_lo_escrito_es_la_misma_solicitud_que_lee_el_cargador():
    r = _revisar(articulos=(MODELO, "", GTIN), cantidad="3", codigo_postal="92173")
    assert r.errores == {}
    pedido = r.solicitud
    assert (pedido.items, pedido.quantity, pedido.date) == ((MODELO, GTIN), 3, DIA)
    assert (pedido.client_alias, pedido.postal_code) == ("Cliente T80", "92173")
    assert [c.value for c in pedido.accepted_conditions] == ["new"]
    assert r.notas["articulo-1"] == "Se buscará como modelo."
    assert r.notas["articulo-3"] == "Se buscará como código de barras."


def test_un_codigo_de_barras_con_un_numero_mal_se_avisa_y_un_repetido_va_una_vez():
    malo = GTIN[:-1] + str((int(GTIN[-1]) + 1) % 10)
    r = _revisar(articulos=(malo, "abc 1", "ABC 1"))
    assert "algún número no cuadra" in r.notas["articulo-1"]
    assert r.solicitud.items == (malo, "abc 1")
    assert "una sola vez" in r.notas["articulo-3"]


@pytest.mark.parametrize(
    ("campo", "cambios"),
    [
        ("articulo-1", {"articulos": ()}),
        ("articulo-1", {"articulos": ("---",)}),
        ("articulo-1", {"articulos": ("x" * 81,)}),
        ("cliente", {"alias": ""}),
        ("cliente", {"alias": "x" * 41}),
        ("cliente", {"alias": "ana@correo.test"}),
        ("cliente", {"alias": "Ana 664 555 0100"}),
        ("cantidad", {"cantidad": ""}),
        ("cantidad", {"cantidad": "0"}),
        ("cantidad", {"cantidad": "1.5"}),
        ("cantidad", {"cantidad": "²"}),
        ("cantidad", {"cantidad": "99999"}),
        ("estado", {"estados": ()}),
        ("estado", {"estados": ("roto",)}),
        ("modalidad", {"modalidad": "otra"}),
        ("cp", {"codigo_postal": "2200"}),
        ("cp", {"codigo_postal": "٣٣٣٣٣"}),
    ],
)
def test_cada_campo_mal_tiene_su_error(campo, cambios):
    r = _revisar(**cambios)
    assert r.solicitud is None and set(r.errores) == {campo}


def test_cuantas_consultas_gasta_y_cuantas_quedan():
    def hoy(items, usadas=0, pausa=()):
        (c,) = comercios_de_hoy([item_de(i) for i in items], {HD: usadas}, pausa, T, CFG)
        return c.estado, c.usa, c.quedan

    assert hoy([]) == (EstadoComercio.CONSULTADO, 0, 8)
    assert hoy([MODELO], 4) == (EstadoComercio.PENDIENTE, 1, 4)
    assert hoy([MODELO, GTIN], 5) == (EstadoComercio.PENDIENTE, 3, 3)
    assert hoy([MODELO, GTIN], 6) == (EstadoComercio.TOPE_DIARIO, 3, 2)
    assert hoy([MODELO], 9)[1:] == (1, 0)
    assert hoy([MODELO], 0, {HD})[0] is EstadoComercio.EN_PAUSA


# --- Guardar ---------------------------------------------------------------------------------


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
def e(request):
    """El entorno de T73 con ``altas``; en PostgreSQL escribe como ``oip_config``."""
    if request.param == "memoria":
        entorno = s.Entorno(_config())
        entorno.altas = RepositorioAltasMemoria(entorno.base, entorno.repo)
        yield entorno
        return
    from configurable_datos import con_rol

    pg = request.getfixturevalue("pg")
    escritor = con_rol(pg, "oip_config")
    entorno = s.Entorno(_config(), motor=pg)
    entorno.altas = RepositorioAltasPostgres(escritor)
    yield entorno
    escritor.dispose()


def _nueva(e, **cambios) -> SolicitudNueva:
    return SolicitudNueva(uuid4(), uuid4(), _revisar(**cambios).solicitud, e.version.id)


def test_guardar_deja_la_busqueda_lista_para_que_oip_ingesta_la_planee(e):
    assert isinstance(e.altas, RepositorioAltas) and e.altas.puede_guardar
    numero = e.altas.guardar(_nueva(e, cantidad="2"), T)
    b = e.repo.leer(numero)
    assert (b.estado, b.items, b.iniciada_en) == (EstadoBusqueda.BUSCANDO, (MODELO,), T)
    assert b.planeada_en is None and b.comercios is None
    guardada = e.repo.solicitud(b.solicitud)
    assert (guardada.solicitud.quantity, guardada.cargada_en) == (2, T)
    # Una vuelta de oip-ingesta no crea otra: planea esa y le pide el trabajo al Worker.
    vuelta = e.servicio.tick(T + MIN)
    assert (vuelta.creadas, vuelta.planeadas, vuelta.pedidos) == ((), (numero,), 1)
    (trabajo,) = e.repo.trabajos(numero)
    assert (trabajo.comercio, trabajo.consulta) == (HD, MODELO)


def test_un_doble_clic_no_pide_dos_veces_y_ya_terminada_se_busca_otra_vez(e):
    primera = e.altas.guardar(_nueva(e), T)
    assert e.altas.guardar(_nueva(e), T + MIN) == primera
    e.servicio.tick(T + MIN)
    (trabajo,) = e.repo.trabajos(primera)
    e.entregar(trabajo, ahora=T + 2 * MIN)
    assert e.servicio.tick(T + 3 * MIN).listas == (primera,)
    segunda = e.altas.guardar(_nueva(e), T + 4 * MIN)
    assert segunda > primera
    assert e.repo.leer(segunda).solicitud == e.repo.leer(primera).solicitud
    # Otro cliente u otra cantidad es otra solicitud.
    tercera = e.altas.guardar(_nueva(e, alias="Otro"), T + 4 * MIN)
    assert e.repo.leer(tercera).solicitud != e.repo.leer(segunda).solicitud


def test_la_que_ya_entro_por_archivo_no_se_duplica(e):
    e.solicitud(items=[MODELO], clientAlias=BIEN.alias, date=DIA.isoformat())
    numero = e.altas.guardar(_nueva(e), T + MIN)
    assert len(e.repo.listar()) == 1 and e.repo.leer(numero).items == (MODELO,)
    assert e.servicio.tick(T + 2 * MIN).creadas == ()


def test_sin_permiso_no_guarda():
    entorno = s.Entorno(_config())
    for altas in (
        RepositorioAltasPostgres(None),
        RepositorioAltasMemoria(entorno.base, entorno.repo, puede_guardar=False),
    ):
        assert not altas.puede_guardar
        with pytest.raises(NoSePuedePedir):
            altas.guardar(_nueva(entorno), T)
    assert entorno.repo.listar() == ()


@pytest.mark.integracion
def test_en_la_base_queda_como_una_carga_terminada_del_tablero(pg):
    entorno = s.Entorno(_config(), motor=pg)
    RepositorioAltasPostgres(pg).guardar(_nueva(entorno), T)
    with pg.connect() as c:
        fila = c.execute(
            text(
                "SELECT file_name, format, loaded, rejected, duplicates, rejected_by_reason::text,"
                " started_at = finished_at FROM load_run"
            )
        ).one()
    assert tuple(fila) == ("tablero", "jsonl", 1, 0, 0, "{}", True)


@pytest.mark.integracion
def test_varios_clics_a_la_vez_dejan_una_sola_busqueda(pg):
    from configurable_datos import con_rol

    entorno = s.Entorno(_config(), motor=pg)
    motor = con_rol(pg, "oip_config")
    altas = RepositorioAltasPostgres(motor)
    with ThreadPoolExecutor(4) as hilos:
        numeros = set(hilos.map(lambda _: altas.guardar(_nueva(entorno), T), range(4)))
    motor.dispose()
    assert len(numeros) == 1 == len(entorno.repo.listar())


# --- MIG-0014 --------------------------------------------------------------------------------


def test_0014_solo_da_y_quita_permisos_de_oip_config():
    subida = tm._sentencias(
        tm._sql(command.upgrade, "0013_configuracion:0014_solicitud_en_tablero")
    )
    grants = [x for x in subida if "alembic_version" not in x and x not in ("BEGIN", "COMMIT")]
    assert grants == [
        "GRANT INSERT ON load_run, client_request, client_search TO oip_config",
        "GRANT SELECT (id, idempotency_key) ON client_request TO oip_config",
        "GRANT SELECT (id, client_request_id, state) ON client_search TO oip_config",
    ]
    bajada = tm._sentencias(
        tm._sql(command.downgrade, "0014_solicitud_en_tablero:0013_configuracion")
    )
    revocados = [x for x in bajada if x.startswith("REVOKE ")]
    assert [x.replace("REVOKE", "GRANT").replace(" FROM ", " TO ") for x in revocados] == [
        *grants[1:],
        grants[0],
    ]


# --- La pantalla -----------------------------------------------------------------------------


class Sitio:
    """El tablero con la parte D, la sesión de Jesús y un Worker que acaba de reportarse."""

    def __init__(self, directorio, config=None, *, puede_guardar=True, entrar=True) -> None:
        self.e = s.Entorno(_config() if config is None else config)
        self.ahora = T
        self.e.adquisicion.latido(1, s.EQUIPO, T)
        self.token, linea = generar_token("lector")
        secretos_en(directorio, (linea_usuario("jesus", CLAVE), self.token, linea))
        ajustes = AjustesWeb.desde_entorno(ENTORNO)

        def reloj() -> dt.datetime:
            return self.ahora

        self.altas = RepositorioAltasMemoria(self.e.base, self.e.repo, puede_guardar=puede_guardar)
        app = crear_app(
            ConsultasLecturaMemoria(
                self.e.base, self.e.config, TIJUANA, adquisicion=self.e.adq, busqueda=self.e.repo
            ),
            ajustes,
            Acceso.desde_archivos(directorio, ajustes, reloj),
            reloj,
            zona="America/Tijuana",
            configurador=Configurador(RepositorioCambiosMemoria(self.e.base)),
            altas=self.altas,
        )
        self.cliente = TestClient(app, follow_redirects=False)
        if entrar:
            datos = {"usuario": "jesus", "contrasena": CLAVE}
            assert self.cliente.post("/entrar", data=datos).status_code == 303

    def abrir(self, ruta: str, estado: int = 200) -> str:
        r = self.cliente.get(ruta)
        assert r.status_code == estado, (ruta, r.status_code, r.text[:300])
        return r.text

    def llenar(self, ruta: str = "/solicitudes/nueva", **cambios) -> dict[str, list[str]]:
        formulario = dict(Pagina(self.abrir(ruta)).formularios["/solicitudes/nueva"])
        for clave, valor in cambios.items():
            nombre = clave.replace("_", "-")
            assert nombre in formulario, nombre
            formulario[nombre] = valor if isinstance(valor, list) else [valor]
        return formulario

    def enviar(self, formulario, estado: int, ruta: str = "/solicitudes/nueva"):
        r = self.cliente.post(ruta, data=formulario)
        assert r.status_code == estado, (r.status_code, r.text[:400])
        return r


@pytest.fixture
def sitio(tmp_path):
    return Sitio(tmp_path)


def _llano(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_el_boton_esta_en_solicitudes_y_en_inicio(sitio):
    lista = sitio.abrir("/solicitudes")
    assert lista.count('href="/solicitudes/nueva"') == 2  # la cabecera y la lista vacía
    assert 'href="/solicitudes/nueva"' in sitio.abrir("/")


def test_se_llena_se_busca_y_se_abre_su_detalle(sitio):
    formulario = sitio.llenar(articulo_1="  3697-27 ", cliente="Taller Pérez")
    # Lo que ya viene puesto: una pieza, los estados de Configuración y "solo enlace".
    assert (formulario["cantidad"], formulario["estado"]) == (["1"], ["new"])
    assert formulario["modalidad"] == ["link_only"]
    r = sitio.enviar(formulario, 303)
    assert r.headers["location"] == "/solicitudes/1"
    detalle = _llano(sitio.abrir("/solicitudes/1"))
    assert "Búsqueda 1 Para Taller Pérez 1 pieza" in detalle
    assert "Buscando" in detalle and "Todavía estamos buscando" in detalle
    assert "Todos los comercios consultados tienen opciones" not in detalle
    assert "El Worker no da señal" not in detalle
    assert "3697-27" in sitio.abrir("/solicitudes")
    assert sitio.e.servicio.tick(T + MIN).planeadas == (1,)


def test_mientras_escribe_dice_como_se_busca_y_cuanto_gasta(sitio):
    assert "Hoy quedan 8 consultas a Home Depot." in _llano(sitio.abrir("/solicitudes/nueva"))
    r = sitio.enviar(
        sitio.llenar(articulo_1=MODELO, articulo_2=GTIN, cp="12"),
        200,
        "/solicitudes/nueva/vista-previa",
    )
    texto = _llano(r.text)
    assert "Se busca en Home Depot: usa 3 de las 8 consultas que quedan hoy." in texto
    assert "Se buscará como código de barras." in texto and "Son 5 números" in texto
    assert "Escribe un nombre corto" not in texto  # al cliente vacío todavía no se le reclama
    assert "<nav" not in r.text and sitio.e.repo.listar() == ()


def test_con_errores_vuelve_con_lo_escrito(sitio):
    r = sitio.enviar(sitio.llenar(articulo_1="<b>M18</b>", cantidad="cero"), 422)
    assert "&lt;b&gt;M18&lt;/b&gt;" in r.text and "<b>M18" not in r.text
    assert "Escribe un nombre corto" in r.text and "Escribe un número entero" in r.text
    assert sitio.e.repo.listar() == ()


def test_sin_consultas_por_hoy_no_se_pierde_lo_escrito(tmp_path):
    sitio = Sitio(tmp_path, _config(tope=2))
    sitio.enviar(sitio.llenar(articulo_1=GTIN, cliente="Uno"), 303)
    sitio.e.servicio.tick(T)  # gasta las 2
    sitio.ahora = T + MIN
    r = sitio.enviar(sitio.llenar(articulo_1=MODELO, cliente="Dos"), 409)
    assert "Home Depot ya no tiene consultas por hoy. Mañana se renuevan." in _llano(r.text)
    assert f'value="{MODELO}"' in r.text and 'value="Dos"' in r.text
    assert len(sitio.e.repo.listar()) == 1
    # Mañana sí (la sesión ya venció: hay que volver a entrar).
    sitio.ahora = T + dt.timedelta(days=1)
    sitio.cliente.post("/entrar", data={"usuario": "jesus", "contrasena": CLAVE})
    sitio.enviar(sitio.llenar(articulo_1=MODELO, cliente="Dos"), 303)


def test_usar_los_datos_en_otra_busqueda(sitio):
    formulario = sitio.llenar(articulo_1=MODELO, cliente="Taller", cantidad="4", cp="92173")
    formulario["estado"] = ["new", "open_box"]
    formulario["modalidad"] = ["buy_and_deliver"]
    sitio.enviar(formulario, 303)
    assert 'href="/solicitudes/nueva?de=1"' in sitio.abrir("/solicitudes/1")
    assert sitio.llenar("/solicitudes/nueva?de=1") == formulario
    assert '<option value="Taller">' in sitio.abrir("/solicitudes/nueva")
    sitio.abrir("/solicitudes/nueva?de=99", 404)


def test_si_el_worker_no_da_senal_se_avisa_antes_y_despues(sitio):
    sitio.ahora = T + dt.timedelta(hours=3)
    assert "El Worker no da señal" in sitio.abrir("/solicitudes/nueva")
    sitio.enviar(sitio.llenar(articulo_1=MODELO, cliente="Uno"), 303)
    assert "El Worker no da señal" in sitio.abrir("/solicitudes/1")


def test_sin_permiso_de_guardar_se_ve_apagado(tmp_path):
    sitio = Sitio(tmp_path, puede_guardar=False)
    html = sitio.abrir("/solicitudes/nueva")
    assert "falta activar el permiso" in html and 'type="submit">' not in html.split("<main")[1]
    sitio.enviar({"articulo-1": MODELO}, 403)


def test_un_token_u_otro_sitio_no_piden_busquedas(tmp_path):
    sitio = Sitio(tmp_path, entrar=False)
    datos = {"articulo-1": MODELO, "cliente": "x", "cantidad": "1", "estado": "new"}
    for ruta in ("/solicitudes/nueva", "/solicitudes/nueva/vista-previa"):
        r = sitio.cliente.post(ruta, data=datos, headers={"Authorization": f"Bearer {sitio.token}"})
        assert r.status_code == 403
    assert sitio.cliente.post("/solicitudes/nueva", data=datos).status_code in (303, 401)
    acceso = {"usuario": "jesus", "contrasena": CLAVE}
    assert sitio.cliente.post("/entrar", data=acceso).status_code == 303
    r = sitio.cliente.post(
        "/solicitudes/nueva", data=datos, headers={"Origin": "https://otro.test"}
    )
    assert r.status_code == 403 and sitio.e.repo.listar() == ()
