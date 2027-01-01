"""Pruebas de DEC-357 y DEC-390: enlaces de búsqueda del artículo (Google y Amazon), la ficha
legible y la hoja de estilos con su huella.

Los enlaces solo se pintan: nada consulta Google ni comercios. El dominio de Amazon de las
pruebas de pantalla es sintético; el real sale de la configuración versionada.
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lectura_datos import SIERRA
from oip.configuracion import cargar_configuracion
from oip.persistencia import tablas
from oip.web.busqueda import atajos, busquedas, dominio_amazon, marca_y_modelo, upc
from oip.web.hoja_de_estilos import BUSQUEDA_JS, HOJA_DE_ESTILOS
from test_lectura_contrato import _articulos_de
from test_t43_vistas import ID_A, Doble, _app, _detalle, _fila
from test_t48_vistas import AL_TEXTO

RAIZ = Path(__file__).resolve().parent.parent
DOMINIO = "tienda.example"
GTIN = "00037103405333"
UPC = "037103405333"


@pytest.fixture(scope="module")
def credenciales():
    from oip.web.acceso import generar_token, linea_usuario

    token, linea_token = generar_token("lector")
    return linea_usuario("ana", "clave-sintetica-9f3"), token, linea_token


@pytest.fixture
def hacer(tmp_path, credenciales):
    def _hacer(consultas, dominio=DOMINIO):
        app = _app(consultas, tmp_path, credenciales, dominio_amazon=dominio)
        cabeceras = {"Authorization": f"Bearer {credenciales[1]}"}
        return TestClient(app, headers=cabeceras, follow_redirects=False)

    return _hacer


# --- Funciones ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gtin", "esperado"),
    [
        (GTIN, UPC),  # GTIN-14 con dos ceros de relleno
        ("0037103405333", UPC),
        (UPC, UPC),
        ("4006381333931", "4006381333931"),  # EAN-13 sin cero de relleno
        ("12345", "12345"),
        (" 00037103405333 ", UPC),
        ("ABC123", None),
        ("", None),
        (None, None),
        ("０１２", None),  # dígitos no ASCII
    ],
)
def test_upc_quita_solo_los_ceros_de_relleno(gtin, esperado):
    assert upc(gtin) == esperado


@pytest.mark.parametrize(
    ("valor", "nombre", "esperado"),
    [
        ("husky|h310mts", "Husky H310MTS", "Husky · H310MTS"),
        ("husky|h310mts", None, "Husky · H310MTS"),
        ("dewalt|dck225d2", "DEWALT DCK225D2", "DEWALT · DCK225D2"),
        ("marcat|t-38a", "Otro nombre", "Marcat · T-38A"),
        ("sin barra", None, "sin barra"),
    ],
)
def test_marca_y_modelo_legible(valor, nombre, esperado):
    assert marca_y_modelo(valor, nombre) == esperado


def test_busquedas_por_codigo_y_por_modelo():
    enlaces = busquedas(GTIN, "Husky H310MTS", DOMINIO)
    assert [(b.sitio, b.por, b.href) for b in enlaces] == [
        ("Google", "código", f"https://www.google.com/search?q={UPC}"),
        ("Amazon", "código", f"https://www.{DOMINIO}/s?k={UPC}"),
        ("Google", "modelo", "https://www.google.com/search?q=Husky+H310MTS"),
        ("Amazon", "modelo", f"https://www.{DOMINIO}/s?k=Husky+H310MTS"),
    ]
    # Sin dominio de Amazon en la configuración: solo Google.
    assert {b.sitio for b in busquedas(GTIN, "Husky H310MTS", None)} == {"Google"}
    # Sin código: solo por modelo; sin nada: nada.
    assert [b.por for b in busquedas(None, "X 1", DOMINIO)] == ["modelo", "modelo"]
    assert busquedas(None, "  ", DOMINIO) == ()


def test_el_texto_se_codifica_en_la_url():
    (google, _) = busquedas(None, 'A&B "x" <y>', DOMINIO)
    assert google.href == "https://www.google.com/search?q=A%26B+%22x%22+%3Cy%3E"


def test_atajos_prefiere_el_codigo_y_si_no_el_nombre():
    def _enlaces(*datos):
        return [(b.sitio, b.href) for b in atajos(*datos)]

    assert _enlaces(GTIN, "Husky H310MTS", DOMINIO) == [
        ("Google", f"https://www.google.com/search?q={UPC}"),
        ("Amazon", f"https://www.{DOMINIO}/s?k={UPC}"),
    ]
    assert _enlaces("no-es-gtin", "Husky H310MTS", DOMINIO) == [
        ("Google", "https://www.google.com/search?q=Husky+H310MTS"),
        ("Amazon", f"https://www.{DOMINIO}/s?k=Husky+H310MTS"),
    ]
    assert [s for s, _ in _enlaces(GTIN, "Husky H310MTS", None)] == ["Google"]
    assert _enlaces("no-es-gtin", "", DOMINIO) == []


def test_el_dominio_de_amazon_sale_de_la_configuracion_versionada():
    config = cargar_configuracion(RAIZ / "config" / "oip-config.yaml").contenido
    comercios = list(config.retailers.values())
    esperado = next(c.domains[0] for c in comercios if c.amazon_listing)
    assert dominio_amazon(comercios) == esperado
    assert dominio_amazon([c for c in comercios if not c.amazon_listing]) is None


# --- Pantallas -----------------------------------------------------------------------------


def _atajos(texto):
    """Los atajos de cada fila: ``[(href, letrero), ...]``."""
    return [
        re.findall(r'href="([^"]+)"[^>]* data-flotante [^>]*>([^<]+)</a>', bloque)
        for bloque in re.findall(r'<span class="atajos">.*?</span></span>', texto, re.S)
    ]


def test_oportunidades_trae_google_y_amazon_por_codigo(hacer):
    texto = hacer(Doble([_fila(gtin=GTIN)])).get("/oportunidades").text
    assert _atajos(texto) == [
        [
            (f"https://www.google.com/search?q={UPC}", "Google"),
            (f"https://www.{DOMINIO}/s?k={UPC}", "Amazon"),
        ]
    ]
    # Cada búsqueda tiene su enlace para la ventana flotante y otro para una pestaña (DEC-391);
    # los dos abren una pestaña si no hay script.
    for sitio in (f"https://www.google.com/search?q={UPC}", f"https://www.{DOMINIO}/s?k={UPC}"):
        abre = f'href="{sitio}" rel="noopener noreferrer" target="_blank"'
        assert texto.count(abre) == 2
        assert f'<a class="en-pestana" {abre} title="Abrir en una pestaña nueva"' in texto
    # Sin código: por el nombre del producto.
    texto = hacer(Doble([_fila()])).get("/oportunidades").text
    assert 'href="https://www.google.com/search?q=Sierra+circular+%28demo%29"' in texto
    assert f'href="https://www.{DOMINIO}/s?k=Sierra+circular+%28demo%29"' in texto


def test_oportunidades_con_pagina_de_amazon_no_repite_el_enlace(hacer):
    pagina = f"https://www.{DOMINIO}/dp/B000000001"
    texto = hacer(Doble([_fila(gtin=GTIN, enlace_amazon=pagina)])).get("/oportunidades").text
    assert f'href="{pagina}"' in texto
    assert texto.count("Amazon ↗</a>") == 1 and ">Amazon</a>" not in texto
    assert [[letrero for _, letrero in fila] for fila in _atajos(texto)] == [["Google"]]


def test_el_detalle_trae_las_cuatro_busquedas(hacer):
    texto = hacer(Doble([], [_detalle(gtin=GTIN)])).get(f"/evaluaciones/{ID_A}").text
    bloque = re.search(r'<p class="enlaces-busqueda".*?</p>', texto, re.S).group(0)
    assert re.findall(r" data-flotante [^>]*>([^<]+)</a>", bloque) == [
        "Google por código",
        "Amazon por código",
        "Google por modelo",
        "Amazon por modelo",
    ]
    assert f'href="https://www.{DOMINIO}/s?k={UPC}"' in bloque
    # Sin dominio de Amazon: solo Google.
    texto = hacer(Doble([], [_detalle(gtin=GTIN)]), dominio=None).get(f"/evaluaciones/{ID_A}")
    assert "Amazon por" not in texto.text and "Google por código" in texto.text


@pytest.fixture(scope="module")
def articulos():
    generador = _articulos_de("memoria")
    lectura = next(generador)
    lectura.datos.repo._escribir(
        [
            (
                tablas.product_identifier,
                {"kind": "gtin", "value": GTIN, "product_id": SIERRA},
            )
        ]
    )
    yield lectura
    generador.close()


def test_la_ficha_muestra_identificadores_legibles_con_sus_busquedas(hacer, articulos):
    texto = hacer(articulos.consultas).get(f"/articulos/{SIERRA}", params={"al": AL_TEXTO}).text
    assert "Identificación: Confirmada" in texto
    assert "confirmed" not in re.sub(r'title="[^"]*"', "", texto)
    assert f'<span title="{GTIN}">{UPC}</span>' in texto
    assert '<span title="marcat|t-38a">MarcaT · T-38A</span>' in texto
    assert f'href="https://www.google.com/search?q={UPC}"' in texto
    assert f'href="https://www.{DOMINIO}/s?k=MarcaT+T-38A"' in texto


def test_la_lista_de_articulos_trae_google_y_amazon(hacer, articulos):
    texto = hacer(articulos.consultas).get("/articulos", params={"al": AL_TEXTO}).text
    assert f'href="https://www.google.com/search?q={UPC}"' in texto  # SIERRA, por código
    assert 'href="https://www.google.com/search?q=MarcaT+T-38B"' in texto  # sin código
    assert f'href="https://www.{DOMINIO}/s?k=MarcaT+T-38B"' in texto
    filas = _atajos(texto)
    assert len(filas) == len(re.findall(r'class="producto" href=', texto))
    assert all([letrero for _, letrero in f] == ["Google", "Amazon"] for f in filas)


# --- Hoja de estilos -----------------------------------------------------------------------


def test_la_hoja_de_estilos_lleva_su_huella(hacer):
    assert re.fullmatch(r"/estaticos/oip\.css\?v=[0-9a-f]{12}", HOJA_DE_ESTILOS)
    cliente = hacer(Doble([]))
    texto = cliente.get("/oportunidades").text
    assert f'<link rel="stylesheet" href="{HOJA_DE_ESTILOS}">' in texto
    assert cliente.get(HOJA_DE_ESTILOS).status_code == 200
    entrar = TestClient(cliente.app).get("/entrar").text
    assert f'<link rel="stylesheet" href="{HOJA_DE_ESTILOS}">' in entrar


def test_la_isla_de_busqueda_solo_va_donde_hay_busquedas(hacer):
    assert re.fullmatch(r"/estaticos/busqueda\.js\?v=[0-9a-f]{12}", BUSQUEDA_JS)
    cliente = hacer(Doble([_fila()], [_detalle()]))
    isla = f'<script src="{BUSQUEDA_JS}" defer></script>'
    for ruta in ("/oportunidades", f"/evaluaciones/{ID_A}"):
        assert isla in cliente.get(ruta).text
    assert "busqueda.js" not in cliente.get("/ayuda").text
    assert cliente.get(BUSQUEDA_JS).status_code == 200
