"""T47: textos de identificadores, ``FiltroArticulos`` y ``validar_serie`` (47.1)."""

import datetime as dt

import pytest

from config_tienda_prueba import configuracion_con_sucursales_prueba
from oip.lectura.filtros import FiltroArticulos, FiltroInvalido, Orden, validar_serie
from oip.lectura.textos import clase_de_identificador

CONFIG = configuracion_con_sucursales_prueba()
AHORA = dt.datetime(2026, 11, 18, 17, 0, tzinfo=dt.UTC)
SECRETO = "valor-secreto-123"


@pytest.mark.parametrize(
    ("clase", "texto"),
    [
        ("gtin", "Código de barras"),
        ("brand_model", "Marca y modelo"),
        ("retailer_sku", "SKU del comercio"),
        ("asin", "ASIN"),
        ("otra_clase", "otra_clase"),
    ],
)
def test_clase_de_identificador(clase, texto):
    assert clase_de_identificador(clase) == texto


def test_el_texto_del_filtro_se_recorta_y_vacio_es_none():
    assert FiltroArticulos(texto="  t-38a ").texto == "t-38a"
    assert FiltroArticulos(texto="   ").texto is None
    assert FiltroArticulos(texto="x" * 100).texto == "x" * 100


@pytest.mark.parametrize("texto", ["x" * 101, 7, b"abc"])
def test_un_texto_invalido_levanta_sin_eco(texto):
    with pytest.raises(FiltroInvalido) as error:
        FiltroArticulos(texto=texto)
    assert error.value.parametro == "texto" and "xxx" not in str(error.value)


def test_el_filtro_de_articulos_valida_sus_campos_sin_eco():
    for campos in (
        {"categorias": {SECRETO}},
        {"categorias": SECRETO},
        {"comercios": SECRETO},
        {"comercios": {""}},
        {"con_oportunidad": SECRETO},
        {"en_revision": 1},
    ):
        with pytest.raises(FiltroInvalido) as error:
            FiltroArticulos(**campos)
        assert SECRETO not in str(error.value)
    filtro = FiltroArticulos(comercios={SECRETO})
    with pytest.raises(FiltroInvalido) as error:
        filtro.validar_comercios(CONFIG)
    assert error.value.parametro == "comercios" and SECRETO not in str(error.value)
    FiltroArticulos(comercios={"tienda-prueba-2", "particular"}).validar_comercios(CONFIG)


def test_las_claves_de_orden_de_articulos():
    assert Orden.desde_texto("-visto", ("visto", "nombre", "descuento")).texto == "-visto"
    with pytest.raises(FiltroInvalido):
        Orden.desde_texto("nivel", ("visto", "nombre", "descuento"))
    with pytest.raises(FiltroInvalido):
        Orden.desde_texto("visto").validar(("nivel", "descuento"))


def test_validar_serie_acepta_rango_y_comercios_validos():
    validar_serie(None, None, None, CONFIG)
    validar_serie(AHORA - dt.timedelta(hours=1), AHORA, "tienda-prueba", CONFIG)
    validar_serie(AHORA, AHORA, "particular", CONFIG)


@pytest.mark.parametrize(
    ("desde", "hasta", "comercio", "parametro"),
    [
        (AHORA, AHORA - dt.timedelta(seconds=1), None, "hasta"),
        (AHORA.replace(tzinfo=None), None, None, "desde"),
        (None, AHORA.replace(tzinfo=None), None, "hasta"),
        (None, None, SECRETO, "comercio"),
        (None, None, 7, "comercio"),
    ],
)
def test_validar_serie_rechaza_sin_eco(desde, hasta, comercio, parametro):
    with pytest.raises(FiltroInvalido) as error:
        validar_serie(desde, hasta, comercio, CONFIG)
    assert error.value.parametro == parametro
    assert SECRETO not in str(error.value)
