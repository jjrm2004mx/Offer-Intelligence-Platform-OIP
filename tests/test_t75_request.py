"""T75 (CTR-24 v1.1; design.md §4 "Ajustes de T75"): el ``REQUEST`` que recibe el Worker y lo que
entrega, de punta a punta en el Core.

``fixtures/t75/worker-request-homedepot.json`` es la salida de ``oip-worker probar --serpapi`` con
la respuesta **sintética** del repo ``oip-worker``: si el contrato se rompe entre los dos repos,
falla aquí. Ninguna prueba consulta un comercio ni SerpApi (DEC-194).
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from oip.adquisicion.planificador import busquedas_externas, tiendas_externas
from oip.busqueda.modelos import EstadoComercio, MotivoOpcion
from oip.busqueda.servicio import tiendas_de, tiendas_del_pedido
from oip.persistencia.busqueda import EstadoBusqueda
from test_t73_servicio import EQUIPO, GTIN, MIN, TP, Entorno, T, _config, _config_serpapi, e

__all__ = ["e"]  # fixture de T73: memoria y PostgreSQL

HD = "homedepot"
MODELO = "ZX 200-A"
SALIDA = Path(__file__).parent / "fixtures" / "t75" / "worker-request-homedepot.json"


def _config_t75(**cambios: Any):
    return _config(
        **{
            "acquisition__tracking__sources": {
                HD: {"via": "serpapi", "daily_cap": 8, "store_codes": ["1034"]}
            },
            f"retailers__{HD}__active": True,
            f"retailers__{HD}__terms_reviewed_on": dt.date(2026, 12, 1),
            f"retailers__{HD}__access_mode": "api",
            **cambios,
        }
    )


def _tomar(e: Entorno, ahora: dt.datetime, comercio: str) -> dict[str, Any]:
    assert e.adquisicion.latido(1, EQUIPO, ahora)
    trabajo = e.recepcion.tomar(json.dumps({"retailer": comercio}).encode(), ahora)
    assert trabajo is not None
    return trabajo


@pytest.mark.scenario("D7")
def test_tomar_un_request_lleva_query_y_las_tiendas_del_servicio_externo():
    e = Entorno(_config_t75())
    e.solicitud(items=[MODELO])
    e.servicio.tick(T)
    trabajo = _tomar(e, T, HD)
    assert (trabajo["kind"], trabajo["accessMode"]) == ("REQUEST", "api")
    assert (trabajo["query"], trabajo["stores"]) == (MODELO, ["1034"])
    assert trabajo["storeCode"] is None and trabajo["prefilter"] is None


def test_un_comercio_sin_servicio_externo_lleva_las_tiendas_de_par_03(e):
    e.solicitud()
    e.servicio.tick(T)
    trabajo = _tomar(e, T, TP)
    assert trabajo["query"] == GTIN
    assert trabajo["stores"] == list(tiendas_de(TP, e.config.contenido))


def test_lo_que_entrega_el_worker_llega_a_la_lista_con_su_recomendada():
    e = Entorno(_config_t75())
    e.solicitud(items=[MODELO])
    e.servicio.tick(T)
    trabajo = _tomar(e, T + MIN, HD)
    observaciones = json.loads(SALIDA.read_text("utf-8"))
    for o in observaciones:
        o["extractedAt"] = (T + MIN).isoformat()
    cuerpo = {
        "crawlJobId": trabajo["crawlJobId"],
        "outcome": "OK",
        "durationMs": 1500,
        "accessMode": "api",
        "observations": observaciones,
        "candidates": [],
    }
    r = e.recepcion.resultados(json.dumps(cuerpo).encode(), T + 2 * MIN)
    assert r == {"accepted": 6, "rejected": []}
    for t in e.repo.trabajos(1):
        if t.comercio != HD:
            e.entregar(t, ahora=T + 3 * MIN)
    assert e.servicio.tick(T + 4 * MIN).listas == (1,)
    b = e.repo.leer(1)
    assert b.estado is EstadoBusqueda.LISTA and b.comercios[HD] is EstadoComercio.CONSULTADO
    opciones = e.repo.opciones(1)
    # Las otras dos candidatas traen otro modelo: el Core no las muestra.
    assert {(o.comercio, o.sucursal, o.total) for o in opciones} == {
        (HD, None, Decimal("449.00")),
        (HD, "1034", Decimal("449.00")),
    }
    assert sum(o.recomendada for o in opciones) == 1


def test_un_envio_sin_costo_conocido_no_se_recomienda():
    e = Entorno(_config_t75())
    e.solicitud(items=["ZX150"])
    e.servicio.tick(T)
    trabajo = _tomar(e, T + MIN, HD)
    observaciones = [
        {**o, "extractedAt": (T + MIN).isoformat()}
        for o in json.loads(SALIDA.read_text("utf-8"))
        if o["model"] == "ZX150"
    ]
    cuerpo = {
        "crawlJobId": trabajo["crawlJobId"],
        "outcome": "OK",
        "durationMs": 1500,
        "accessMode": "api",
        "observations": observaciones,
    }
    e.recepcion.resultados(json.dumps(cuerpo).encode(), T + 2 * MIN)
    for t in e.repo.trabajos(1):
        if t.comercio != HD:
            e.entregar(t, ahora=T + 3 * MIN)
    e.servicio.tick(T + 4 * MIN)
    opciones = e.repo.opciones(1)
    assert len(opciones) == 2 and not any(o.recomendada for o in opciones)
    en_linea = next(o for o in opciones if o.sucursal is None)
    assert en_linea.motivo == MotivoOpcion.NO_DISPONIBLE


def test_cada_request_gasta_una_busqueda_por_tienda_y_otra_si_es_gtin():
    assert busquedas_externas(MODELO, ()) == 1
    assert busquedas_externas(MODELO, ("1034",)) == 1
    assert busquedas_externas(GTIN, ("1034",)) == 2
    assert busquedas_externas(GTIN, ("1034", "0675")) == 3


def test_tiendas_del_servicio_externo_solo_zonas_1_y_2():
    assert tiendas_externas(HD, _config_serpapi()) == ("1034",)  # sin PAR-03: la de sources
    cfg = _config_t75(
        acquisition__tracking__sources={
            HD: {"via": "serpapi", "daily_cap": 8, "store_codes": ["1034", "0675"]}
        },
        stores__0675={"retailer": HD, "garita_km": 60},  # fuera de las Zonas 1 y 2
    ).contenido
    assert tiendas_del_pedido(HD, cfg) == ("1034",)
    assert tiendas_externas(TP, cfg) == ()
