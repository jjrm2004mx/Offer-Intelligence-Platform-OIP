"""T100 (DEC-385): las ofertas que ya no aparecen pasan a histórico, sin borrarse."""

from __future__ import annotations

import datetime as dt
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

import test_t77_descubiertos as t77
from oip.configurable.catalogo import secciones
from oip.persistencia.historico import (
    dias_de_vigencia,
    es_historico,
    paso_a_historico,
    publicaciones_historicas,
    vueltas,
)
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria

AHORA = dt.datetime(2026, 12, 30, 12, tzinfo=dt.UTC)
DIA = dt.timedelta(days=1)
ZONA = ZoneInfo("America/Tijuana")


def _pagina(nao, dias, categoria="tools", estado="OK"):
    return {
        "retailer": "homedepot",
        "category": categoria,
        "nao": nao,
        "state": estado,
        "seen_at": AHORA - dias * DIA,
    }


def test_la_vuelta_es_la_pagina_mas_atrasada():
    paginas = [_pagina(0, 6), _pagina(0, 1), _pagina(24, 5), _pagina(48, 0, estado="ALTO")]
    assert vueltas(paginas, AHORA) == {("homedepot", "tools"): AHORA - 5 * DIA}
    assert vueltas([_pagina(0, 20)], AHORA) == {}


@pytest.mark.parametrize(
    ("visto", "vuelta", "historico"),
    [
        (2, 1, False),  # reciente
        (5, 1, True),  # vieja y su página ya se leyó completa
        (5, 6, False),  # vieja, pero falta releer alguna página
        (5, None, False),  # su página no se ha leído
        (15, None, True),  # más de 14 días sin verla
    ],
)
def test_solo_pasa_a_historico_si_su_pagina_se_releyo(visto, vuelta, historico):
    corte = None if vuelta is None else AHORA - vuelta * DIA
    assert es_historico(AHORA - visto * DIA, corte, AHORA, 3) is historico


def test_un_precio_reciente_mantiene_activa_la_publicacion():
    vieja, leida = uuid4(), uuid4()

    def fila(publicacion):
        return {
            "retailer": "homedepot",
            "category": "tools",
            "listing_id": publicacion,
            "first_seen_at": AHORA - 9 * DIA,
            "last_seen_at": AHORA - 5 * DIA,
        }

    salida = publicaciones_historicas(
        [fila(vieja), fila(leida), fila(None)],
        [(leida, AHORA - DIA), (vieja, AHORA - 8 * DIA)],
        [_pagina(0, 1)],
        AHORA,
        3,
        ZONA,
    )
    assert salida == {vieja}


def test_la_lista_lo_marca_y_no_se_confirma():
    ing = t77.Ingesta77(t77._config())
    t77._diez(ing)
    tarde = t77.T + 20 * DIA
    ing.servicio.tick(tarde)
    assert not ing.tracks()


def test_el_tablero_tiene_el_plazo_y_vacio_son_tres_dias():
    cfg = t77._config().contenido
    assert dias_de_vigencia(cfg) == 3
    busqueda = next(s for s in secciones(cfg) if s.slug == "busqueda")
    campo = {c.clave: c for c in busqueda.campos()}["acquisition.offer_expiry_days"]
    assert campo.opcional


# --- Ofertas del día (T101, DEC-388) ---------------------------------------------------------

DEL_DIA = ("homedepot", "daily-deals")
#: 23:30 del 29 de diciembre en Tijuana (ya es 30 en UTC).
NOCHE = dt.datetime(2026, 12, 30, 7, 30, tzinfo=dt.UTC)


@pytest.mark.parametrize(
    ("pagina", "minutos", "historico"),
    [
        (DEL_DIA, 29, False),  # 23:59, el mismo día en Tijuana
        (DEL_DIA, 30, True),  # 00:00: venció, aunque su página no se haya releído
        (("homedepot", "tool-deals"), 30, False),  # las demás siguen con su plazo
        (("target", "daily-deals"), 30, False),
    ],
)
def test_la_oferta_del_dia_vence_a_medianoche_de_tijuana(pagina, minutos, historico):
    al = NOCHE + dt.timedelta(minutes=minutos)
    assert paso_a_historico(pagina, NOCHE, {}, al, 3, ZONA) is historico


def test_a_la_publicacion_del_dia_solo_la_mantiene_un_precio_de_hoy():
    de_ayer, de_hoy, en_otra_lista = uuid4(), uuid4(), uuid4()

    def fila(publicacion, categoria):
        return {
            "retailer": "homedepot",
            "category": categoria,
            "listing_id": publicacion,
            "first_seen_at": AHORA - DIA,
            "last_seen_at": AHORA - DIA,
        }

    salida = publicaciones_historicas(
        [
            fila(de_ayer, "daily-deals"),
            fila(de_hoy, "daily-deals"),
            fila(en_otra_lista, "daily-deals"),
            fila(en_otra_lista, "tool-deals"),
        ],
        [(de_ayer, AHORA - DIA), (de_hoy, AHORA), (en_otra_lista, AHORA - DIA)],
        [],
        AHORA,
        3,
        ZONA,
    )
    assert salida == {de_ayer}


def test_la_oferta_del_dia_sale_de_la_cola_y_de_la_lista_al_dia_siguiente():
    def tablero(ing, al):
        lectura = ConsultasLecturaMemoria(
            ing.base, ing.config, "America/Tijuana", adquisicion=ing.adq
        )
        return {d.seguimiento.codigo for d in lectura.descubiertos(al)}

    for categoria, sigue in (("daily-deals", False), ("tool-deals", True)):
        ing = t77.Ingesta77(t77._config())
        documento = t77._doc()
        documento["pagina"]["categoria"] = categoria
        ing.descubrir(documento)
        assert "HISTORICO" not in tablero(ing, t77.T + t77.MIN)
        manana = t77.T + DIA
        assert ("HISTORICO" not in tablero(ing, manana)) is sigue
        ing.servicio.tick(manana)
        assert bool(ing.tracks()) is sigue
