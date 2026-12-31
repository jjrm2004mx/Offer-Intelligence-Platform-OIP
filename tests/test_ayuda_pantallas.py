"""Ayuda de cada pantalla: el ? del encabezado (DEC-386).

Datos sintéticos; nada consulta comercios.
"""

import pytest

from oip.lectura import textos
from oip.web.ayuda import AYUDA, ayuda_de
from oip.web.vistas._comun import _ENTORNO

SECCIONES_DEL_MENU = [
    "inicio",
    "oportunidades",
    "articulos",
    "viajes",
    "tiendas",
    "descubiertos",
    "solicitudes",
    "compras",
    "revision_manual",
    "cargas",
    "configuracion",
]


@pytest.mark.scenario("DEC-386")
@pytest.mark.parametrize("seccion", SECCIONES_DEL_MENU)
def test_cada_seccion_del_menu_tiene_ayuda_completa(seccion: str) -> None:
    ayuda = ayuda_de(seccion)
    assert ayuda is not None
    for campo in ("titulo", "sirve", "datos", "puedes"):
        assert ayuda[campo].strip(), f"falta {campo} en {seccion}"


@pytest.mark.scenario("DEC-386")
def test_la_ayuda_no_tiene_secciones_sin_menu() -> None:
    assert set(AYUDA) == set(SECCIONES_DEL_MENU)


@pytest.mark.scenario("DEC-386")
def test_una_pantalla_sin_seccion_no_tiene_ayuda() -> None:
    assert ayuda_de("") is None
    assert ayuda_de("no_existe") is None


@pytest.mark.scenario("DEC-386")
def test_el_encabezado_muestra_la_ayuda_solo_con_ayuda() -> None:
    plantilla = _ENTORNO.get_template("base.html")
    base = {
        "hoja_de_estilos": "/x.css",
        "titulos": textos.TITULOS,
        "activa": "inicio",
        "tema": None,
    }

    con = plantilla.render(**base, ayuda=ayuda_de("inicio"))
    assert 'popovertarget="ayuda-pantalla"' in con
    assert 'id="ayuda-pantalla"' in con
    assert "Qué significan sus datos." in con

    sin = plantilla.render(**base, ayuda=None)
    assert "ayuda-pantalla" not in sin


@pytest.mark.scenario("DEC-387")
def test_la_pantalla_cómo_funciona_tiene_sus_diagramas_y_el_enlace() -> None:
    plantilla = _ENTORNO.get_template("ayuda.html")
    html = plantilla.render(
        hoja_de_estilos="/x.css", titulos=textos.TITULOS, activa="ayuda", tema=None, ayuda=None
    )
    assert "De la tienda a la recomendación" in html
    assert "Lo que pide un cliente" in html
    assert "SerpApi, en una pantalla" in html
    assert "Oportunidades puede verse vacía" in html
    assert "<script" not in html.replace('<script src="/estaticos/htmx.min.js" defer></script>', "")
