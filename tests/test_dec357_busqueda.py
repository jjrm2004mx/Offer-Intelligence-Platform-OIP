"""Enlaces de búsqueda del artículo (DEC-357): funciones puras y textos."""

from oip.catalogos import Identificacion
from oip.lectura import textos
from oip.lectura.formato import Codigo
from oip.lectura.modelos import IdentificadorLeido
from oip.web.busqueda import busqueda_rapida, busquedas, codigo_para_buscar, marca_y_modelo


def _id(clase: str, valor: str) -> IdentificadorLeido:
    return IdentificadorLeido(Codigo(codigo=clase, texto=clase), valor)


HUSKY = (_id("gtin", "00037103405333"), _id("brand_model", "husky|h310mts"))


def test_el_codigo_se_busca_sin_ceros_de_relleno():
    assert codigo_para_buscar("00037103405333") == "037103405333"  # UPC-A
    assert codigo_para_buscar("04006381333931") == "4006381333931"  # EAN-13
    assert codigo_para_buscar("10012345678902") == "10012345678902"  # GTIN-14 real
    assert codigo_para_buscar("000000000000") == "000000000000"


def test_la_marca_y_el_modelo_se_leen_con_las_mayusculas_del_nombre():
    assert marca_y_modelo("husky|h310mts", "Husky H310MTS") == "Husky · H310MTS"
    assert marca_y_modelo("black+decker|bd 1", "BLACK+DECKER BD 1") == "BLACK+DECKER · BD 1"
    # Sin nombre o con otro nombre: la clave con el separador legible.
    assert marca_y_modelo("husky|h310mts") == "husky · h310mts"
    assert marca_y_modelo("husky|h310mts", "Juego de llaves") == "husky · h310mts"


def test_las_cuatro_busquedas_en_orden():
    todas = busquedas("Husky H310MTS", HUSKY, "amazon.com")
    assert [(b.donde, b.por) for b in todas] == [
        ("Google", "código de barras"),
        ("Amazon", "código de barras"),
        ("Google", "marca y modelo"),
        ("Amazon", "marca y modelo"),
    ]
    assert todas[0].href == "https://www.google.com/search?q=037103405333"
    assert todas[1].href == "https://www.amazon.com/s?k=037103405333"
    assert todas[2].href == "https://www.google.com/search?q=Husky+H310MTS"
    assert todas[3].href == "https://www.amazon.com/s?k=Husky+H310MTS"


def test_sin_dominio_de_amazon_solo_google_y_sin_codigo_por_el_nombre():
    assert {b.donde for b in busquedas("Husky H310MTS", HUSKY, None)} == {"Google"}
    solo_nombre = busquedas("Juego <raro> & más", (), None)
    assert [b.href for b in solo_nombre] == [
        "https://www.google.com/search?q=Juego+%3Craro%3E+%26+m%C3%A1s"
    ]
    assert busquedas(None, (), "amazon.com") == ()


def test_el_atajo_buscar_prefiere_el_codigo():
    assert busqueda_rapida("Husky H310MTS", HUSKY) == "https://www.google.com/search?q=037103405333"
    assert busqueda_rapida("Husky H310MTS") == "https://www.google.com/search?q=Husky+H310MTS"
    assert busqueda_rapida("  ") is None


def test_la_identificacion_sale_en_espanol():
    assert textos.etiqueta(Identificacion.CONFIRMED) == "Confirmada"
    assert textos.etiqueta("confirmed") == "Confirmada"
    assert textos.etiqueta(Identificacion.UNCONFIRMED) == "No confirmada"
