"""T94: Target se descubre primero con su tarea de Chrome y SerpApi queda de respaldo (DEC-379).

El respaldo por categoría y hora, lo que se aparta del tope del día, la categoría que un artículo
conserva y el tablero. Datos sintéticos, sin red.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

import pytest

import test_migraciones_integracion as ti
import test_t66_ingesta as t66
import test_t77_descubiertos as t77
import test_t81_otros_comercios as t81
from oip.adquisicion.planificador import Catalogo, DescubiertoPendiente, planificar
from oip.adquisicion.tipos import TipoTrabajo
from oip.configurable.catalogo import secciones
from oip.configuracion import ErrorConfiguracion, cargar_configuracion
from oip.persistencia.adquisicion import tablas
from test_t64_configuracion import PRODUCCION

T, MIN, HORA = t77.T, t77.MIN, dt.timedelta(hours=1)  # 10:00 en Tijuana
AHORA = T.astimezone(dt.UTC)
MEDIODIA = AHORA + 2 * HORA
TARGET = "target"
motor = ti.motor


def _config(**cambios: Any):
    descubrimiento = {
        "categories": ["tools", "home_lighting"],
        "prefilter_min_discount_pct": 40,
        "urls": {},
        "source": "external",
        "backup_from_hour": 12,
    }
    return t81._config(
        acquisition__discovery__target={**descubrimiento, **cambios}, reserva=2, tope=8
    )


def _plan(ahora: dt.datetime, paginas: Any = (), hechos: Any = (), cfg: Any = None):
    catalogo = Catalogo(
        descubiertos=tuple(
            DescubiertoPendiente(
                TARGET, t81.CANONICA[TARGET].format(90000001 + n), "tools", Decimal(90 - n)
            )
            for n in range(20)
        ),
        paginas_externas={(TARGET, c): leida for c, leida in dict(paginas).items()},
    )
    nuevos = planificar(catalogo, hechos, {}, ahora, (cfg or _config()).contenido, consultas_hoy={})
    de_target = [n for n in nuevos if n.comercio == TARGET]
    return (
        [n.objetivo for n in de_target if n.tipo is TipoTrabajo.DISCOVER],
        sum(n.tipo is TipoTrabajo.TRACK for n in de_target),
    )


def _doc(categoria_oip: str | None = "tools", item: str = "90000001", **cambios: Any):
    """Una página de la tarea de Chrome de Target."""
    datos = t81._doc(TARGET, item)
    datos["fuente"] = "navegador"
    nao = cambios.pop("nao", 0)
    url = f"https://www.target.com/c/{categoria_oip or 'clearance'}/-/N-5q0ga?Nao={nao}"
    datos["pagina"] |= {
        "categoria": categoria_oip or "clearance",
        "categoriaOip": categoria_oip,
        "url": url,
        "nao": nao,
        **cambios,
    }
    datos["idempotencyKey"] = f"{TARGET}|{url}|2026-12-16T09:58-08:00"
    return datos


# --- El respaldo ----------------------------------------------------------------------------


def test_antes_de_la_hora_espera_a_chrome_y_aparta_sus_consultas():
    # 8 al día, 2 de clientes y 2 apartadas: quedan 4 para ratificar.
    assert _plan(AHORA) == ([], 4)


def test_desde_la_hora_busca_solo_lo_que_no_llego_hoy():
    assert _plan(MEDIODIA) == (["tools", "home_lighting"], 4)
    assert _plan(MEDIODIA, {"tools": AHORA}) == (["home_lighting"], 5)
    ayer = AHORA - 24 * HORA
    assert _plan(MEDIODIA, {"tools": ayer}) == (["tools", "home_lighting"], 4)


def test_con_todo_leido_por_chrome_no_gasta_en_buscar():
    todo = {"tools": AHORA, "home_lighting": AHORA}
    assert _plan(AHORA, todo) == ([], 6)
    assert _plan(MEDIODIA, todo) == ([], 6)


def test_el_respaldo_es_una_vez_al_dia_y_dentro_del_tope():
    hecho = t81._hecho(TipoTrabajo.DISCOVER, "tools")
    assert _plan(MEDIODIA, hechos=[hecho]) == (["home_lighting"], 4)
    gastadas = [t81._hecho(TipoTrabajo.TRACK, f"https://x/{n}") for n in range(6)]
    assert _plan(MEDIODIA, hechos=gastadas) == ([], 0)


def test_sin_hora_de_respaldo_solo_descubre_chrome():
    assert _plan(MEDIODIA, cfg=_config(backup_from_hour=None)) == ([], 6)


def test_el_respaldo_exige_fuente_externa_y_un_servicio():
    for cambios in ({"source": "serpapi"}, {"source": None}):
        with pytest.raises(ErrorConfiguracion, match="target.backup_from_hour"):
            _config(**cambios)
    with pytest.raises(ErrorConfiguracion, match="target.backup_from_hour"):
        _config(backup_from_hour=24)


# --- Lo que llega ---------------------------------------------------------------------------


def _llega_y_planifica(ing: t77.Ingesta77) -> None:
    def discover(ahora: dt.datetime) -> list[str]:
        ing.servicio.tick(ahora)
        return sorted(
            t.objetivo
            for t in ing.adq.trabajos_creados_desde(AHORA - 24 * HORA)
            if t.comercio == TARGET and t.tipo is TipoTrabajo.DISCOVER
        )

    r = ing.descubrir(_doc())
    assert r.status_code == 200, r.text
    assert r.json()["aTrack"] == 1
    # Una página detenida no cuenta como leída, y una de SerpApi tampoco.
    alto = _doc("home_lighting", estado="ALTO", motivo="CAPTCHA") | {"productos": []}
    assert ing.descubrir(alto).status_code == 200
    api = t81._doc(TARGET, "90000002")
    api["pagina"]["categoriaOip"] = "home_lighting"
    assert ing.descubrir(api).status_code == 200
    assert ing.adq.catalogo(AHORA).paginas_externas.keys() == {(TARGET, "tools")}
    assert discover(AHORA) == []
    assert discover(MEDIODIA) == ["home_lighting"]


def _conserva_la_categoria(ing: t77.Ingesta77) -> None:
    ing.descubrir(_doc("tools"))
    r = ing.descubrir(_doc(None))  # "Toda la liquidación", sin categoría
    assert r.status_code == 200, r.text
    assert r.json()["aTrack"] == 1
    assert ing.adq.categorias_descubiertas(TARGET, "1815", ["90000001", "90000009"]) == {
        "90000001": "tools"
    }
    assert [d.categoria for d in ing.adq.descubiertos_pendientes()] == ["tools"]
    # El que nunca tuvo categoría sigue sin ella y no se ratifica.
    assert ing.descubrir(_doc(None, "90000009", nao=24)).json()["aTrack"] == 0


def test_la_pagina_de_chrome_cubre_su_categoria():
    _llega_y_planifica(t77.Ingesta77(_config()))


def test_una_pagina_sin_categoria_no_se_la_quita_al_articulo():
    ing = t77.Ingesta77(_config())
    _conserva_la_categoria(ing)
    fila = next(f for f in ing.adq.filas(tablas.discovered_item) if f["item_id"] == "90000001")
    assert (fila["category"], fila["oip_category"], fila["times_seen"]) == (
        "clearance",
        "tools",
        2,
    )


@pytest.mark.integracion
@pytest.mark.parametrize("prueba", [_llega_y_planifica, _conserva_la_categoria])
def test_igual_en_postgres(motor, prueba):
    from oip.persistencia.adquisicion import RepositorioAdquisicionPostgres
    from oip.persistencia.repositorios import RepositorioPostgres

    ti._alembic(motor, ti.command.upgrade, "head")
    ing = t66.Ingesta(
        _config(), base=RepositorioPostgres(motor), adq=RepositorioAdquisicionPostgres(motor)
    )
    ing.__class__ = t77.Ingesta77
    prueba(ing)


def test_best_buy_entra_igual_por_chrome():
    """Con la configuración de producción y Best Buy encendido (DEC-380)."""
    ing = t77.Ingesta77(
        t81._config(
            "bestbuy",
            acquisition__discovery__bestbuy={
                "categories": ["electronics", "video_games"],
                "prefilter_min_discount_pct": 40,
                "urls": {},
                "source": "external",
                "backup_from_hour": 12,
            },
        )
    )
    datos = t81._doc("bestbuy", "6500001")
    datos["fuente"] = "navegador"
    datos["pagina"] |= {
        "categoria": "headphones",
        "categoriaOip": "electronics",
        "url": "https://www.bestbuy.com/site/searchpage.jsp?id=pcat17071&cp=2",
        "nao": 18,
    }
    datos["idempotencyKey"] = f"bestbuy|{datos['pagina']['url']}|2026-12-16T09:58-08:00"
    r = ing.descubrir(datos)
    assert r.status_code == 200, r.text
    assert r.json()["aTrack"] == 1
    assert ing.adq.catalogo(AHORA).paginas_externas.keys() == {("bestbuy", "electronics")}


# --- Configuración y tablero -----------------------------------------------------------------


@pytest.mark.parametrize(("comercio", "nombre"), [(TARGET, "Target"), ("bestbuy", "Best Buy")])
def test_en_produccion_va_por_chrome_con_respaldo(comercio, nombre):
    c = cargar_configuracion(PRODUCCION).contenido
    propio = c.acquisition.discovery[comercio]
    assert (propio.source, propio.backup_from_hour) == ("external", 12)
    assert c.acquisition.discovery["homedepot"].backup_from_hour is None
    seccion = next(s for s in secciones(c) if s.slug == "busqueda")
    grupos = {g.titulo: g for g in seccion.grupos}
    texto = grupos[f"Descubrir ofertas en {nombre}"].texto
    assert "La tarea de Chrome" in texto and "SerpApi la busca una vez" in texto
    hora = "SerpApi busca lo que falte desde las"
    con_hora = [t for t, g in grupos.items() if any(p.etiqueta == hora for p in g.piezas)]
    assert con_hora == ["Descubrir ofertas en Target", "Descubrir ofertas en Best Buy"]
