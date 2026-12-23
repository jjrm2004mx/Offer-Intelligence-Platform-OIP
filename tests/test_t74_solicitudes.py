"""T74: tablero de la búsqueda por artículo: Solicitudes, detalle, CSV y API (CMP-79; CTR-34).

La lista de D1 (T72) se guarda con el repositorio de la parte D (T73) y se lee con
``ConsultasLectura`` en memoria y, con base, en PostgreSQL **como** ``oip_lector`` (MIG-0012 le
da solo las columnas de la solicitud que muestra el tablero). La web se prueba con
``TestClient``. Todo sintético: ningún comercio se consulta y ninguna prueba abre la red
(DEC-194).
"""

from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import io
import re
from decimal import Decimal
from importlib import util
from pathlib import Path
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import event, text

import test_migraciones as tm
import test_t06_tester as t06
import test_t72_opciones as t72
import test_t73_servicio as s
from oip.busqueda.modelos import EstadoComercio
from oip.busqueda.opciones import armar_opciones
from oip.lectura.filtros import ESTADOS_BUSQUEDA, FiltroInvalido, FiltroSolicitudes
from oip.lectura.puerto import DemasiadasFilas
from oip.persistencia.busqueda import EstadoBusqueda, tablas
from oip.persistencia.lectura import _solicitudes
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from oip.persistencia.lectura.postgres import ConsultasLecturaPostgres
from oip.persistencia.repositorios import crear_motor
from oip.web.acceso import Acceso, generar_token, linea_usuario
from oip.web.ajustes import AjustesWeb
from oip.web.app import crear_app
from pantalla import activa
from test_t42_api import ENTORNO, secretos_en

RAIZ = Path(__file__).resolve().parent.parent
TIJUANA = ZoneInfo("America/Tijuana")
T, MIN = s.T, s.MIN
ALIAS = s.ALIAS
CP = "92173"  # código postal sintético
#: La lista de T72 se armó a ``t72.AHORA``: la búsqueda empieza 10 min antes y se lee 5 min
#: después ("hace 15 min").
INICIO = t72.AHORA - 10 * MIN
AL = t72.AHORA + 5 * MIN


# --- Datos ------------------------------------------------------------------------------------


def _con_uuid(datos: list[Any]) -> list[Any]:
    """Los datos de T72 con referencias UUID (TAB-31 guarda ``observation_ids`` como UUID)."""
    return [
        dataclasses.replace(d, referencia=str(UUID(int=0x7401_0000 + i)))
        for i, d in enumerate(datos, start=1)
    ]


def _guardar(e: s.Entorno, lista: Any, estados: dict[str, EstadoComercio], *, cuando=INICIO) -> int:
    """Una búsqueda de la solicitud cargada con la lista dada, ``LISTA`` a ``cuando + 5 min``."""
    (guardada,) = e.repo.solicitudes_sin_busqueda()
    numero = e.repo.crear(guardada, cuando, solo_si_no_hay=True)
    assert e.repo.guardar_plan(numero, estados, (), cuando)
    assert e.repo.guardar_lista(numero, lista, EstadoBusqueda.LISTA, estados, cuando + 5 * MIN)
    return numero


def _d1(e: s.Entorno) -> int:
    e.solicitud(modality="buy_and_deliver", postalCode=CP)
    lista = armar_opciones(
        t72._solicitud(), _con_uuid(t72._d1_datos()), t72._estados(), t72.AHORA, t72._cfg()
    )
    return _guardar(e, lista, t72._estados())


def _d5(e: s.Entorno) -> int:
    e.solicitud(quantity=3)
    datos = [
        t72._obs("target", "100.00", cantidad=3),
        t72._obs("bestbuy", "85.00", cantidad=2),
        t72._obs("gamestop", "95.00", cantidad=1),
    ]
    lista = armar_opciones(
        t72._solicitud(quantity=3), _con_uuid(datos), t72._estados(), t72.AHORA, t72._cfg()
    )
    return _guardar(e, lista, t72._estados())


def _lector(motor):
    """Un motor sobre la misma base que entra con ``SET ROLE oip_lector`` (rol NOLOGIN)."""
    lector = crear_motor(motor.url)

    @event.listens_for(lector, "connect")
    def _rol(conexion, _registro):  # pragma: no cover - lo llama SQLAlchemy
        # Fuera de una transacción: un ROLLBACK posterior no debe devolver el rol del dueño.
        conexion.autocommit = True
        with conexion.cursor() as cursor:
            cursor.execute("SET ROLE oip_lector")
        conexion.autocommit = False

    return lector


class Lado:
    """El entorno de T73 y su lectura: en memoria, o en PostgreSQL como ``oip_lector``."""

    def __init__(self, motor=None) -> None:
        self.e = s.Entorno(motor=motor)
        self.motor_lector = None if motor is None else _lector(motor)
        if motor is None:
            self.lectura = ConsultasLecturaMemoria(
                self.e.base, self.e.config, TIJUANA, busqueda=self.e.repo
            )
        else:
            self.lectura = ConsultasLecturaPostgres(self.motor_lector, self.e.config, TIJUANA)


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def lado(request):
    if request.param == "memoria":
        yield Lado()
        return
    motor = crear_motor(t06._url())
    t06._limpiar(motor)
    try:
        t06._alembic(motor, "upgrade", "head")
        ld = Lado(motor)
        yield ld
        ld.motor_lector.dispose()
    finally:
        t06._limpiar(motor)
        motor.dispose()


# --- Lectura: lista y detalle ------------------------------------------------------------------


@pytest.mark.scenario("D1")
def test_d1_la_lista_da_numero_alias_fecha_estado_recomendada_y_total(lado):
    _d1(lado.e)
    (fila,) = lado.lectura.solicitudes(FiltroSolicitudes(), AL)
    assert (fila.numero, fila.alias, fila.articulos) == (1, ALIAS, (s.GTIN,))
    assert (fila.estado.codigo, fila.estado.texto) == ("LISTA", "Lista")
    assert fila.resultado.texto == "Con opciones disponibles"
    assert fila.recomendada == "Walmart · wm-chula-vista"
    assert (fila.total.valor, fila.total.texto) == (Decimal("299.00"), "$299.00")
    assert fila.fecha.relativo == "hace 15 min"
    assert fila.terminada.relativo == "hace 10 min"


@pytest.mark.scenario("D1")
def test_d1_el_detalle_da_los_dos_grupos_sin_opciones_ahorro_impuesto_y_costos_aparte(lado):
    _d1(lado.e)
    d = lado.lectura.solicitud(1, AL)
    assert (d.alias, d.cantidad, d.codigo_postal) == (ALIAS, 1, CP)
    assert d.modalidad.texto == d.modalidad_sugerida.texto == "Jesús compra y entrega"
    assert [c.texto for c in d.estados_aceptados] == ["Nuevo"]
    assert [(o.cadena.texto, o.sucursal, o.total.texto) for o in d.disponibles] == [
        ("Walmart", "wm-chula-vista", "$299.00"),
        ("Walmart", None, "$329.00"),
        ("Amazon", None, "$339.99"),
    ]
    rec = d.recomendada
    assert rec.recomendada and [o.recomendada for o in d.disponibles] == [True, False, False]
    assert (rec.confianza.texto, rec.calidad.texto) == ("Media", "Precio competitivo")
    assert rec.disponibilidad.texto == "En existencia"
    assert (rec.modo_compra.texto, rec.vendedor.texto, rec.estado.texto) == (
        "Tienda física",
        "El comercio",
        "Nuevo",
    )
    assert rec.consultada.relativo == "hace 45 min"  # hace cuánto se consultó (contra AHORA)
    # Impuesto con la tasa por omisión (S-25): $299.00 × 7.75 % = $23.17, mostrado aparte.
    assert (rec.impuesto.texto, d.tasa_impuesto.texto) == ("$23.17", "7.75 %")
    (otra,) = d.otras
    assert (otra.sucursal, otra.total.texto, otra.motivo) == (
        "wm-national-city",
        "$289.00",
        "confianza Baja o sin dato",
    )
    assert not otra.recomendada and otra.confianza.texto == "Baja"
    sin = {c.comercio.texto: c.texto for c in d.sin_opciones}
    assert sin["Home Depot"] == "sin resultado"
    assert "Walmart" not in sin and "Amazon" not in sin
    assert (d.ahorro.texto, d.viaje.texto, d.entrega.texto, d.costos.texto) == (
        "$30.00",
        "$55.00",
        "$9.50",
        "$64.50",
    )
    assert d.par == () and d.aviso is None
    assert [o.posicion for o in d.opciones] == [1, 2, 3, 4]


@pytest.mark.scenario("D5")
def test_d5_el_detalle_da_el_par_con_su_ahorro_a_1_decimal(lado):
    _d5(lado.e)
    d = lado.lectura.solicitud(1, AL)
    assert d.recomendada.total.texto == "$300.00"
    assert [(o.cadena.texto, o.piezas) for o in d.par] == [("Best Buy", 2), ("GameStop", 1)]
    parte = d.par[0]
    assert (parte.total.texto, parte.ahorro.texto, parte.ahorro_pct.texto) == (
        "$265.00",
        "$35.00",
        "11.7 %",
    )
    assert {o.motivo for o in d.otras} == {"solo 2 piezas", "solo 1 pieza"}


def test_d2_sin_opciones_disponibles_dice_repetir_mas_tarde(lado):
    lado.e.solicitud()
    datos = [t72._obs("walmart", "289.00", hace_min=180, estado="limited_stock", modo="tienda",
                      tienda="wm-national-city")]  # fmt: skip
    lista = armar_opciones(
        t72._solicitud(), _con_uuid(datos), t72._estados(), t72.AHORA, t72._cfg()
    )
    _guardar(lado.e, lista, t72._estados())
    d = lado.lectura.solicitud(1, AL)
    assert d.resultado.texto == "Sin opciones disponibles"
    assert d.aviso == "repetir la búsqueda más tarde"
    assert d.recomendada is None and d.ahorro is None and d.costos is None
    (fila,) = lado.lectura.solicitudes(FiltroSolicitudes(), AL)
    assert fila.recomendada is None and fila.total is None


def test_buscando_sin_lista_y_filtros_por_estado_fecha_y_al(lado):
    _d1(lado.e)
    # Otra búsqueda de la misma solicitud, todavía BUSCANDO (oip solicitud buscar).
    guardada = lado.e.repo.solicitud(lado.e.repo.leer(1).solicitud)
    assert lado.e.repo.crear(guardada, INICIO + 20 * MIN, solo_si_no_hay=False) == 2
    al = INICIO + 30 * MIN
    assert [f.numero for f in lado.lectura.solicitudes(FiltroSolicitudes(), al)] == [2, 1]
    buscando = lado.lectura.solicitud(2, al)
    assert buscando.estado.texto == "Buscando" and buscando.resultado is None
    assert buscando.disponibles == () and buscando.sin_opciones == ()
    assert buscando.terminada is None and buscando.tasa_impuesto is None
    por_estado = FiltroSolicitudes(estados=frozenset({"BUSCANDO"}))
    assert [f.numero for f in lado.lectura.solicitudes(por_estado, al)] == [2]
    desde = FiltroSolicitudes(desde=INICIO + 10 * MIN)
    assert [f.numero for f in lado.lectura.solicitudes(desde, al)] == [2]
    hasta = FiltroSolicitudes(hasta=INICIO + 10 * MIN)
    assert [f.numero for f in lado.lectura.solicitudes(hasta, al)] == [1]
    # Nada posterior a ``al``.
    assert [f.numero for f in lado.lectura.solicitudes(FiltroSolicitudes(), INICIO + MIN)] == [1]
    assert lado.lectura.solicitud(2, INICIO + MIN) is None
    assert lado.lectura.solicitud(99, al) is None


def test_el_csv_exporta_todo_o_nada(lado):
    _d1(lado.e)
    detalles = lado.lectura.solicitudes_detalle(FiltroSolicitudes(), AL, 4)
    assert [len(d.opciones) for d in detalles] == [4]
    with pytest.raises(DemasiadasFilas):
        lado.lectura.solicitudes_detalle(FiltroSolicitudes(), AL, 3)


def test_el_enlace_a_la_ficha_sale_de_la_observacion(lado):
    """Con el servicio de T73: la observación que entró por el cargador da el producto."""
    e = lado.e
    e.solicitud()
    e.servicio.tick(T)
    for t in e.repo.trabajos(1):
        e.entregar(t, [s._obs(t.comercio, "49.00", T + 4 * MIN)], ahora=T + 5 * MIN)
    assert e.servicio.tick(T + 6 * MIN).listas == (1,)
    d = lado.lectura.solicitud(1, T + 7 * MIN)
    assert d.recomendada is not None and d.recomendada.articulo is not None
    assert {o.articulo for o in d.opciones} == {d.recomendada.articulo}
    assert d.recomendada.url.startswith("https://")


def test_sin_repositorio_de_la_parte_d_no_hay_solicitudes():
    e = s.Entorno()
    lectura = ConsultasLecturaMemoria(e.base, e.config, TIJUANA)
    assert lectura.solicitudes(FiltroSolicitudes(), T) == ()
    assert lectura.solicitud(1, T) is None


def test_filtro_de_estado_desconocido_y_rango_al_reves():
    with pytest.raises(FiltroInvalido):
        FiltroSolicitudes(estados=frozenset({"TERMINADA"}))
    with pytest.raises(FiltroInvalido):
        FiltroSolicitudes(desde=T, hasta=T - MIN)


def test_los_catalogos_escritos_coinciden():
    assert {e.value for e in EstadoBusqueda} == ESTADOS_BUSQUEDA
    assert _migracion_0012().COLUMNAS_LECTOR == _solicitudes.COLUMNAS_SOLICITUD
    # El CSV lleva cada columna de TAB-31 (con la búsqueda delante; observation_ids al final).
    from oip.lectura.columnas import COLUMNAS_SOLICITUDES_OPCIONES

    assert len(COLUMNAS_SOLICITUDES_OPCIONES) == len(tablas.client_search_option.columns) + 2


# --- Web ---------------------------------------------------------------------------------------


@pytest.fixture
def web(tmp_path):
    lado = Lado()
    _d1(lado.e)
    token, linea_token = generar_token("lector")
    secretos_en(tmp_path, (linea_usuario("ana", "clave-sintetica-74a"), token, linea_token))
    ajustes = AjustesWeb.desde_entorno({**ENTORNO, "OIP_WEB_CSV_MAX_FILAS": "4"})
    reloj = lambda: AL  # noqa: E731
    acceso = Acceso.desde_archivos(tmp_path, ajustes, reloj)
    app = crear_app(lado.lectura, ajustes, acceso, reloj, zona="America/Tijuana")
    cliente = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    cliente.lado = lado  # type: ignore[attr-defined]
    return cliente


@pytest.mark.scenario("D1")
def test_pantalla_solicitudes_con_menu_lista_y_filtros(web):
    html = web.get("/solicitudes").text
    assert activa(html) == "Solicitudes"
    assert re.findall(r'<a class="producto" href="([^"]+)">([^<]+)</a>', html) == [
        ("/solicitudes/1", "042100005264")
    ]
    assert ALIAS in html  # el alias se ve en el tablero (design.md §9)
    assert '<span class="ins ins-exito">Lista</span>' in html
    assert "Walmart · wm-chula-vista" in html and "$299.00" in html
    assert "hace 15 min" in html
    # Una pestaña por estado que tenga búsquedas, con su cuenta; las fechas, como filtro.
    assert re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)<span class="cuenta">(\d+)<', html) == [
        ("/solicitudes", "Todas", "1"),
        ("/solicitudes?estado=LISTA", "Listas", "1"),
    ]
    assert 'type="date" name="desde"' in html
    assert "/api/v1/solicitudes?al=" in html and "formato=csv" in html
    vacia = web.get("/solicitudes?estado=PARCIAL")
    assert "Sin búsquedas con estos filtros" in vacia.text
    fragmento = web.get("/solicitudes?estado=LISTA", headers={"HX-Request": "true"})
    assert "<nav" not in fragmento.text and 'id="tabla-solicitudes"' in fragmento.text
    assert web.get("/solicitudes?estado=OTRO").status_code == 400
    assert web.get("/solicitudes?otro=1").status_code == 400
    # Un campo vacío del formulario es un campo sin usar.
    assert web.get("/solicitudes?desde=&hasta=").status_code == 200


@pytest.mark.scenario("D1")
def test_pantalla_detalle_con_grupos_sin_opciones_ahorro_y_costos_aparte(web):
    html = web.get("/solicitudes/1").text
    assert "Búsqueda 1" in html and ALIAS in html and CP in html
    assert 'id="tabla-disponibles"' in html and 'id="tabla-otras"' in html
    assert 'id="tabla-par"' not in html
    assert html.count('class="recomendada"') == 1 and "Recomendada</span>" in html
    assert "confianza Baja o sin dato" in html
    assert '<span class="data-strong">Home Depot</span>: sin resultado' in html
    assert 'Ahorro frente a la siguiente</dt><dd class="num positivo">$30.00' in html
    assert "$55.00" in html and "$9.50" in html and "$64.50" in html
    assert "7.75 %" in html and "$23.17" in html
    assert '<span class="ins ins-aviso">Confianza media</span>' in html  # guía §7.3
    assert 'rel="noopener noreferrer" target="_blank">Ver en el comercio ↗</a>' in html
    assert "hace 45 min" in html
    assert web.get("/solicitudes/99").status_code == 404
    assert web.get("/solicitudes/abc").status_code == 404
    assert web.get("/solicitudes/1?otro=1").status_code == 400


def test_api_json_con_montos_como_texto_y_sin_alias(web):
    r = web.get("/api/v1/solicitudes")
    assert r.status_code == 200
    (fila,) = r.json()["filas"]
    assert fila["total"] == {"valor": "299.00", "texto": "$299.00"}
    assert fila["estado"] == {"codigo": "LISTA", "texto": "Lista"}
    assert "alias" not in fila
    detalle = web.get("/api/v1/solicitudes/1")
    assert detalle.status_code == 200
    d = detalle.json()
    assert d["numero"] == 1 and d["disponibles"][0]["recomendada"] is True
    assert d["disponibles"][0]["precio"] == {"valor": "299.00", "texto": "$299.00"}
    assert d["costos"]["valor"] == "64.50"
    assert "alias" not in d and "codigo_postal" not in d
    assert ALIAS not in r.text + detalle.text and CP not in detalle.text
    assert web.get("/api/v1/solicitudes?estado=LISTA").json()["filas"][0]["numero"] == 1
    assert web.get("/api/v1/solicitudes?estado=OTRO").json()["detail"].count("«estado»") == 1
    assert web.get("/api/v1/solicitudes/99").status_code == 404


def _csv(respuesta) -> list[list[str]]:
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.headers["content-type"].startswith("text/csv")
    return list(csv.reader(io.StringIO(respuesta.content.decode("utf-8-sig"))))


def test_csv_con_las_columnas_de_tab_31_cifras_guardadas_y_sin_alias(web):
    r = web.get("/api/v1/solicitudes?formato=csv")
    assert 'filename="solicitudes-' in r.headers["content-disposition"]
    encabezados, *filas = _csv(r)
    assert encabezados[:6] == ["Búsqueda", "Estado de la búsqueda", "Iniciada", "Posición",
                               "Grupo", "Recomendada"]  # fmt: skip
    assert len(filas) == 4
    fila = dict(zip(encabezados, filas[0], strict=True))
    assert (fila["Búsqueda"], fila["Grupo"], fila["Recomendada"]) == ("1", "Disponible", "sí")
    assert (fila["Precio"], fila["Total"], fila["Impuesto estimado"]) == (
        "299.00",
        "299.00",
        "23.17",
    )
    assert (fila["Viaje"], fila["Entrega"], fila["Ahorro"]) == ("55.00", "9.50", "30.00")
    assert fila["Cadena"] == "Walmart" and fila["Sucursal"] == "wm-chula-vista"
    assert dict(zip(encabezados, filas[3], strict=True))["Motivo"] == "confianza Baja o sin dato"
    assert ALIAS not in r.text and CP not in r.text
    uno = web.get("/api/v1/solicitudes/1?formato=csv")
    assert 'filename="solicitud-1-' in uno.headers["content-disposition"]
    assert len(_csv(uno)) == 5


def test_csv_con_mas_opciones_que_el_maximo_es_400(web):
    lado = web.lado  # type: ignore[attr-defined]
    guardada = lado.e.repo.solicitud(lado.e.repo.leer(1).solicitud)
    numero = lado.e.repo.crear(guardada, INICIO, solo_si_no_hay=False)
    lista = armar_opciones(
        t72._solicitud(), _con_uuid(t72._d1_datos()), t72._estados(), t72.AHORA, t72._cfg()
    )
    lado.e.repo.guardar_plan(numero, t72._estados(), (), INICIO)
    lado.e.repo.guardar_lista(numero, lista, EstadoBusqueda.LISTA, t72._estados(), INICIO + MIN)
    r = web.get("/api/v1/solicitudes?formato=csv")
    assert r.status_code == 400 and "máximo" in r.json()["detail"]
    assert web.get("/api/v1/solicitudes/2?formato=csv").status_code == 200


# --- MIG-0012 ----------------------------------------------------------------------------------


def _migracion_0012():
    ruta = RAIZ / "migrations" / "versions" / "0012_lector_solicitudes.py"
    spec = util.spec_from_file_location("m0012", ruta)
    modulo = util.module_from_spec(spec)
    spec.loader.exec_module(modulo)  # type: ignore[union-attr]
    return modulo


def test_0012_da_al_lector_solo_las_columnas_de_la_solicitud_que_muestra():
    sql = tm._sql(command.upgrade, "0011_busqueda:0012_lector_solicitudes")
    (grant,) = [x for x in tm._sentencias(sql) if x.startswith("GRANT ")]
    assert grant == (
        "GRANT SELECT (id, client_alias, quantity, accepted_conditions, modality, postal_code)"
        " ON client_request TO oip_lector"
    )
    baja = tm._sql(command.downgrade, "0012_lector_solicitudes:0011_busqueda")
    (revoke,) = [x for x in tm._sentencias(baja) if x.startswith("REVOKE ")]
    assert revoke.startswith("REVOKE SELECT (id, client_alias,") and "FROM oip_lector" in revoke


@pytest.mark.integracion
def test_0012_el_lector_lee_esas_columnas_y_nada_mas_y_la_bajada_lo_quita():
    import test_migraciones_integracion as ti

    motor = crear_motor(t06._url())
    t06._limpiar(motor)
    try:
        t06._alembic(motor, "upgrade", "head")
        lector = _lector(motor)
        try:
            with lector.connect() as c:
                c.execute(text("SELECT id, client_alias, postal_code FROM client_request"))
            for columna in ("load_run_id", "idempotency_key", "items", "date"):
                with lector.connect() as c, pytest.raises(Exception, match="permission denied"):
                    c.execute(text(f"SELECT {columna} FROM client_request"))  # noqa: S608
            with lector.begin() as c, pytest.raises(Exception, match="permission denied|read-only"):
                c.execute(text("UPDATE client_request SET client_alias = 'x'"))
        finally:
            lector.dispose()
        ti._alembic(motor, command.downgrade, "0011_busqueda")
        lector = _lector(motor)
        try:
            with lector.connect() as c, pytest.raises(Exception, match="permission denied"):
                c.execute(text("SELECT client_alias FROM client_request"))
        finally:
            lector.dispose()
        ti._alembic(motor, command.upgrade, "head")
        assert ti._revision(motor) == ti._HEAD
    finally:
        t06._limpiar(motor)
        motor.dispose()


def test_la_fecha_de_la_lista_es_la_de_tijuana(lado):
    _d1(lado.e)
    (fila,) = lado.lectura.solicitudes(FiltroSolicitudes(), AL)
    assert fila.fecha.texto == "18 dic 2026, 09:50"
    assert fila.fecha.utc == INICIO.astimezone(dt.UTC)
