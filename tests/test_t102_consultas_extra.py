"""T102 (DEC-389): buscar para un cliente aunque se hayan acabado las consultas de hoy.

Las consultas extra salen del mes, que nunca se rebasa, y no le quitan nada al día. Todo
sintético: ningún comercio se consulta (DEC-194).
"""

from __future__ import annotations

import datetime as dt
import json

import pytest
from alembic import command

import test_migraciones as tm
import test_migraciones_integracion as ti
import test_t80_nueva_busqueda as t80
from oip.adquisicion.equipo import ReporteWorker, Topes
from oip.busqueda.modelos import EstadoComercio, item_de
from oip.busqueda.servicio import planear
from oip.entradas.capturas import SolicitudCliente
from oip.persistencia.lectura._hoy import _consultas
from test_t80_nueva_busqueda import DIA, GTIN, HD, MIN, MODELO, Sitio, T, _config, _llano

pytestmark = pytest.mark.scenario("DEC-389")
e, pg = t80.e, t80.pg  # los entornos de T80: en memoria y en PostgreSQL como ``oip_config``
SIN = "Home Depot ya no tiene consultas por hoy. Mañana se renuevan."
CASILLA = "Buscar hoy de todos modos en Home Depot"
VISTA = "/solicitudes/nueva/vista-previa"


def _mes(sitio, usadas: int, tope: int = 250, dia: dt.date = DIA) -> None:
    sitio.e.adq.guardar_reporte(ReporteWorker(T, dia, 1, usadas, Topes(1, 0, tope)))


@pytest.fixture
def agotado(tmp_path) -> Sitio:
    """Home Depot con una consulta al día, ya gastada y contestada."""
    sitio = Sitio(tmp_path, _config(tope=1))
    sitio.enviar(sitio.llenar(articulo_1="ZX-1", cliente="Uno"), 303)
    sitio.e.servicio.tick(T)
    sitio.e.entregar(sitio.e.repo.trabajos(1)[0], ahora=T + MIN)
    sitio.e.servicio.tick(T + 2 * MIN)
    sitio.ahora = T + 3 * MIN
    _mes(sitio, 8)
    return sitio


def _con_extra(sitio, **cambios) -> dict[str, list[str]]:
    return {**sitio.llenar(articulo_1=MODELO, cliente="Dos", **cambios), "extra": ["1"]}


# --- El plan ---------------------------------------------------------------------------------


def _plan(*, extra: bool, usadas: int = 1, agotados=()):
    pedido = SolicitudCliente.model_construct(items=(MODELO,))
    cfg = _config(tope=1).contenido
    return planear(pedido, {}, {}, {HD: usadas}, (), T, cfg, agotados=agotados, extra=extra)


def test_sin_pedirlo_no_cambia_nada_y_con_extra_se_consulta():
    assert _plan(extra=False).comercios[HD] is EstadoComercio.TOPE_DIARIO
    plan = _plan(extra=True)
    assert plan.comercios[HD] is EstadoComercio.PENDIENTE
    assert plan.pedidos == ((HD, item_de(MODELO)),) and plan.extras == {HD}
    assert _plan(extra=True, usadas=0, agotados={HD}).extras == {HD}


def test_si_hoy_alcanza_no_se_gasta_como_extra():
    plan = _plan(extra=True, usadas=0)
    assert plan.pedidos and plan.extras == frozenset()


def test_las_extra_no_cuentan_en_el_tope_del_dia():
    fila = {"retailer": HD, "kind": "REQUEST", "query": MODELO, "target": MODELO}
    (c,) = _consultas([{**fila, "extra": x} for x in (True, False)], _config().contenido)
    assert c.usadas == 1


# --- Guardar, planear y dar el trabajo (en memoria y en PostgreSQL) --------------------------


def test_la_busqueda_extra_llega_marcada_al_worker(e):
    import dataclasses

    normal = e.altas.guardar(t80._nueva(e), T)
    extra = e.altas.guardar(dataclasses.replace(t80._nueva(e, alias="Otro"), extra=True), T)
    assert [e.repo.leer(n).extra for n in (normal, extra)] == [False, True]
    # Ya no le quedan consultas al Worker: la normal no se pide y la extra sí.
    e.servicio._agotados = lambda ahora: frozenset({HD})
    e.servicio.tick(T + MIN)
    assert e.repo.trabajos(normal) == ()
    (trabajo,) = e.repo.trabajos(extra)
    assert trabajo.extra
    assert e.adquisicion.latido(1, t80.s.EQUIPO, T + MIN)
    dado = e.recepcion.tomar(json.dumps({}).encode(), T + MIN)
    assert (dado["kind"], dado["query"], dado["extra"]) == ("REQUEST", MODELO, True)


# --- La pantalla -----------------------------------------------------------------------------


def test_con_consultas_no_se_ofrece(tmp_path):
    assert 'id="c-extra"' not in Sitio(tmp_path).abrir("/solicitudes/nueva")


def test_sin_consultas_ofrece_buscar_de_todos_modos_y_dice_cuanto_gasta(agotado):
    texto = _llano(agotado.abrir("/solicitudes/nueva"))
    assert SIN in texto and CASILLA in texto and "Este mes quedan 242 de 250." in texto
    formulario = agotado.llenar(articulo_1=MODELO, articulo_2=GTIN, cliente="Dos")
    texto = _llano(agotado.enviar(formulario, 200, VISTA).text)
    assert SIN in texto and "Usa 3 consultas extra; este mes quedan 242 de 250." in texto
    r = agotado.enviar({**formulario, "extra": ["1"]}, 200, VISTA)
    assert "Se busca en Home Depot con 3 consultas extra." in _llano(r.text)
    assert "checked" in r.text and "es-peligro" not in r.text and SIN not in _llano(r.text)


def test_se_marca_y_se_busca_sin_gastar_lo_del_dia(agotado):
    agotado.enviar(agotado.llenar(articulo_1=MODELO, cliente="Dos"), 409)  # sin marcarla, igual
    r = agotado.enviar(_con_extra(agotado), 303)
    assert r.headers["location"] == "/solicitudes/2"
    assert agotado.e.servicio.tick(agotado.ahora).pedidos == 1
    assert agotado.e.repo.trabajos(2)[0].extra
    assert "1 de 1" in _llano(agotado.abrir("/"))


def test_sin_consultas_en_el_mes_no_se_puede(agotado):
    _mes(agotado, 250)
    texto = _llano(agotado.abrir("/solicitudes/nueva"))
    assert "Este mes no quedan consultas de 250" in texto and CASILLA not in texto
    _mes(agotado, 249)
    r = agotado.enviar(_con_extra(agotado, articulo_2=GTIN), 409)
    assert "Este mes solo quedan 1 de 250" in _llano(r.text) and 'value="Dos"' in r.text
    assert len(agotado.e.repo.listar()) == 1
    # El reporte del mes pasado no cuenta para este.
    _mes(agotado, 250, dia=DIA - dt.timedelta(days=40))
    agotado.enviar(_con_extra(agotado), 303)


def test_sin_reporte_de_la_pc_se_deja_pedir(agotado):
    agotado.e.adq.guardar_reporte(ReporteWorker(T))
    assert CASILLA in _llano(agotado.abrir("/solicitudes/nueva"))
    agotado.enviar(_con_extra(agotado), 303)


def test_desde_el_detalle_de_la_que_se_quedo_sin_consultar(agotado):
    agotado.e.solicitud(instante=agotado.ahora, items=[MODELO])
    agotado.e.servicio.tick(agotado.ahora)
    texto = _llano(agotado.abrir("/solicitudes/2"))
    assert "Faltó buscar en Home Depot" in texto and "Buscar de todos modos" in texto
    assert "Usa 1 consulta extra; este mes quedan 242 de 250." in texto
    assert "Faltó buscar" not in _llano(agotado.abrir("/solicitudes/1"))
    r = agotado.enviar({"extra": ["1"]}, 303, "/solicitudes/2/extra")
    assert r.headers["location"] == "/solicitudes/3"
    agotado.e.servicio.tick(agotado.ahora)
    assert agotado.e.repo.trabajos(3)[0].extra
    _mes(agotado, 250)
    texto = _llano(agotado.abrir("/solicitudes/2"))
    assert "no quedan consultas" in texto and "Buscar de todos modos" not in texto
    agotado.enviar({"extra": ["1"]}, 409, "/solicitudes/2/extra")
    # Mañana hay consultas: se busca con las del día.
    agotado.ahora = T + dt.timedelta(days=1)
    agotado.cliente.post("/entrar", data={"usuario": "jesus", "contrasena": t80.CLAVE})
    assert "Buscar otra vez" in _llano(agotado.abrir("/solicitudes/2"))


def test_un_token_no_pide_consultas_extra(agotado):
    from fastapi.testclient import TestClient

    sin_sesion = TestClient(agotado.cliente.app, follow_redirects=False)
    token = {"Authorization": f"Bearer {agotado.token}"}
    assert sin_sesion.post("/solicitudes/1/extra", data={}, headers=token).status_code == 403


# --- MIG-0021 --------------------------------------------------------------------------------


def test_0021_solo_agrega_y_quita_extra():
    sube = tm._sql(command.upgrade, "0020_descuento_decide:0021_consultas_extra")
    for tabla in ("client_search", "crawl_job"):
        assert f"ALTER TABLE {tabla} ADD COLUMN extra BOOLEAN DEFAULT false NOT NULL" in sube
    baja = tm._sql(command.downgrade, "0021_consultas_extra:0020_descuento_decide")
    assert baja.count("DROP COLUMN extra") == 2 and "DROP TABLE" not in baja


@pytest.mark.integracion
def test_0021_baja_y_vuelve_a_subir_con_busquedas_guardadas(pg):
    entorno = t80.s.Entorno(_config(), motor=pg)
    entorno.altas = t80.RepositorioAltasPostgres(pg)
    numero = entorno.altas.guardar(t80._nueva(entorno), T)
    ti._alembic(pg, command.downgrade, "0020_descuento_decide")
    ti._alembic(pg, command.upgrade, "head")
    assert entorno.repo.leer(numero).extra is False
