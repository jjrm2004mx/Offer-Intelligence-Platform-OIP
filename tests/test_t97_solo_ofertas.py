"""T97: el descuento decide, sin exigir categoría, y SerpApi solo confirma precios (DEC-382).

El mínimo de la configuración activa vale al momento, lo que llega sin categoría lleva la de
omisión, Descubiertos solo trae ofertas y Artículos separa lo de clientes. Datos
sintéticos, sin red.
"""

from __future__ import annotations

import json

import pytest

import test_migraciones as tm
import test_migraciones_integracion as ti
import test_t75_request as t75
import test_t77_descubiertos as t77
from oip.adquisicion.planificador import DescubiertoPendiente
from oip.adquisicion.servicio import ServicioAdquisicion
from oip.catalogos import Categoria
from oip.configurable.archivo import unir
from oip.configuracion import cargar_configuracion
from oip.lectura.filtros import ORDEN_ARTICULOS, FiltroArticulos, FiltroInvalido
from oip.persistencia.adquisicion import tablas
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from oip.persistencia.lectura.postgres import ConsultasLecturaPostgres
from test_t64_configuracion import PRODUCCION

T, HD, _producto = t77.T, t77.HD, t77._producto
motor = ti.motor
ENTRE_20_Y_40 = [
    _producto("100000001", "100.00", "78.00"),  # 22 %
    _producto("100000002", "100.00", "70.00"),  # 30 %
    _producto("100000003", "100.00", "50.00"),  # 50 %
]


def _lectura(ing: t77.Ingesta77, cfg) -> ConsultasLecturaMemoria:
    return ConsultasLecturaMemoria(ing.base, cfg, "America/Tijuana", adquisicion=ing.adq)


@pytest.mark.scenario("A7")
def test_cambiar_el_minimo_vale_al_momento_para_lo_ya_visto():
    ing = t77.Ingesta77(t77._con_minimo(40))
    ing.descubrir(productos=ENTRE_20_Y_40)
    for minimo, quedan in ((40, {"100000003"}), (25, {"100000002", "100000003"}), (60, set())):
        cfg = t77._con_minimo(minimo)
        assert {d.item_id for d in _lectura(ing, cfg).descubiertos(T)} == quedan
        servicio = ServicioAdquisicion(ing.adq, cfg)
        pendientes = servicio._catalogo(T).descubiertos
        assert {d.url.rsplit("/", 1)[1] for d in pendientes} == quedan


@pytest.mark.scenario("A7")
def test_sin_categoria_se_confirma_con_la_de_omision():
    ing = t77.Ingesta77(t77._con_minimo(25, default_category="home_kitchen"))
    ing.descubrir(categoria_oip=None, productos=ENTRE_20_Y_40)
    (_, dos, tres) = sorted(ing.items())
    ing.servicio.tick(T)
    assert {(t.objetivo.rsplit("/", 1)[1], t.categoria) for t in ing.tracks()} == {
        (dos, "home_kitchen"),
        (tres, "home_kitchen"),
    }
    (primera, *_) = _lectura(ing, ing.config).descubiertos(T)
    assert primera.categoria_oip is None  # no se inventa: la pantalla la muestra vacía


def test_en_produccion_todo_comercio_encendible_trae_su_categoria_de_omision():
    c = cargar_configuracion(PRODUCCION).contenido
    de_chrome = {k: d for k, d in c.acquisition.discovery.items() if d.source == "external"}
    assert set(de_chrome) == {HD, "target", "bestbuy", "walmart"}
    assert {d.default_category for d in de_chrome.values()} == {Categoria.HOME_KITCHEN}
    assert set(c.categories) == set(Categoria)  # cualquiera se puede evaluar


def test_al_instalar_se_quita_el_respaldo_y_se_queda_el_minimo_del_tablero():
    respaldo = {"source": "external", "categories": ["tools"], "urls": {}, "backup_from_hour": 12}
    fuentes = {
        HD: {"via": "serpapi", "daily_cap": 8, "store_codes": ["1034"]},
        "target": {"via": "serpapi", "daily_cap": 12, "client_reserve": 2, "store_codes": ["203"]},
    }

    def _cfg(target):
        return t77._config(
            acquisition__discovery__target=target, acquisition__tracking__sources=fuentes
        ).contenido

    antes = {**respaldo, "prefilter_min_discount_pct": 40}
    original = _cfg(antes)
    del_tablero = {**respaldo, "prefilter_min_discount_pct": 20}
    tablero = _cfg(del_tablero)
    nuevo = {**antes, "prefilter_min_discount_pct": 25, "default_category": "home_kitchen"}
    del nuevo["backup_from_hour"]
    archivo = _cfg(nuevo)
    target = unir(original, tablero, archivo, "2026-12-29.T1").contenido.acquisition.discovery[
        "target"
    ]
    assert (target.backup_from_hour, target.prefilter_min_discount_pct) == (None, 20)
    assert target.default_category is Categoria.HOME_KITCHEN


def test_un_pendiente_acepta_no_tener_categoria():
    assert DescubiertoPendiente(HD, "https://x", None, 30).categoria is None


# --- Artículos -------------------------------------------------------------------------------


def _busca_un_cliente(e: t75.Entorno) -> None:
    e.solicitud(items=[t75.MODELO])
    e.servicio.tick(t75.T)
    trabajo = t75._tomar(e, t75.T + t75.MIN, HD)
    observaciones = json.loads(t75.SALIDA.read_text("utf-8"))
    for o in observaciones:
        o["extractedAt"] = (t75.T + t75.MIN).isoformat()
    cuerpo = {
        "crawlJobId": trabajo["crawlJobId"],
        "outcome": "OK",
        "durationMs": 1500,
        "accessMode": "api",
        "observations": observaciones,
        "candidates": [],
    }
    r = e.recepcion.resultados(json.dumps(cuerpo).encode(), t75.T + 2 * t75.MIN)
    assert r["accepted"] == 6


def _origenes(e: t75.Entorno, al) -> dict[str | None, int]:
    if e.motor is None:
        lectura = ConsultasLecturaMemoria(e.base, e.config, "America/Tijuana", adquisicion=e.adq)
    else:
        lectura = ConsultasLecturaPostgres(e.motor, e.config, "America/Tijuana")
    return {
        o: len(lectura.articulos_todos(FiltroArticulos(origen=o), ORDEN_ARTICULOS, al, 100))
        for o in (None, "ofertas", "clientes")
    }


@pytest.mark.parametrize("en", ["memoria", pytest.param("pg", marks=pytest.mark.integracion)])
def test_articulos_separa_lo_que_solo_busco_un_cliente(en, request):
    base = None
    if en == "pg":
        base = request.getfixturevalue("motor")
        ti._con_timescale(base)
        ti._alembic(base, ti.command.upgrade, "head")
    config = t75._config_t75(acquisition__discovery__homedepot__source="external")
    e = t75.Entorno(config, motor=base)
    _busca_un_cliente(e)
    al = t75.T + 5 * t75.MIN
    antes = _origenes(e, al)
    assert antes["clientes"] == antes[None] == 3 and antes["ofertas"] == 0
    # Uno de ellos sale después en una página de ofertas: ya es una oferta.
    item = json.loads(t75.SALIDA.read_text("utf-8"))[0]["productUrl"].rsplit("/", 1)[1]
    pagina = t77._doc([_producto(item, "900.00", "449.00")], visto=t75.T + 3 * t75.MIN)
    e.recepcion.descubrimientos(json.dumps(pagina).encode(), t75.T + 4 * t75.MIN)
    e.adq.enlazar_descubiertos(HD)
    despues = _origenes(e, al)
    assert (despues[None], despues["ofertas"], despues["clientes"]) == (3, 1, 2)


def test_un_origen_desconocido_es_un_error():
    with pytest.raises(FiltroInvalido):
        FiltroArticulos(origen="otro")


# --- MIG-0020 --------------------------------------------------------------------------------


@pytest.mark.integracion
def test_0020_sube_baja_y_vuelve_a_subir(motor):
    from oip.persistencia.adquisicion import RepositorioAdquisicionPostgres
    from oip.persistencia.repositorios import RepositorioPostgres

    ti._con_timescale(motor)
    ti._alembic(motor, ti.command.upgrade, "head")
    ing = t77.t66.Ingesta(
        t77._con_minimo(25),
        base=RepositorioPostgres(motor),
        adq=RepositorioAdquisicionPostgres(motor),
    )
    ing.__class__ = t77.Ingesta77
    assert ing.descubrir(categoria_oip=None).json()["aTrack"] == 1

    def pasa() -> bool:
        with motor.connect() as c:
            return c.execute(tablas.discovered_item.select()).mappings().one()["passes_prefilter"]

    assert pasa() is True
    ti._alembic(motor, ti.command.downgrade, "0019_reporte_worker")
    assert pasa() is False
    assert not ti._privilegio(motor, "oip_lector", "worker_receipt", "SELECT")
    ti._alembic(motor, ti.command.upgrade, "head")
    assert ti._privilegio(motor, "oip_lector", "worker_receipt", "SELECT")


def test_0020_no_toca_otra_tabla():
    sql = tm._sql(tm.command.upgrade, "0019_reporte_worker:0020_descuento_decide")
    assert "discovered_item" in sql and "GRANT SELECT ON worker_receipt TO oip_lector" in sql
