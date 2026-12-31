"""T100 (DEC-385): las ofertas que ya no aparecen pasan a histórico, sin borrarse."""

from __future__ import annotations

import datetime as dt
from uuid import uuid4

import pytest

import test_t77_descubiertos as t77
from oip.configurable.catalogo import secciones
from oip.persistencia.historico import (
    dias_de_vigencia,
    es_historico,
    publicaciones_historicas,
    vueltas,
)

AHORA = dt.datetime(2026, 12, 30, 12, tzinfo=dt.UTC)
DIA = dt.timedelta(days=1)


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
