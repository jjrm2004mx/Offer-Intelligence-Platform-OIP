"""Pruebas de T48 (48.2) de req-2026-0001-c-tablero: la lista y la ficha de Artículos (CMP-38).

Datos sintéticos de ``lectura_datos_articulos`` sobre el adaptador en memoria, con el armado de
la app de ``test_t43_vistas`` (sesión por token) y un doble que cambia nombres para probar el
escape. Nada consulta comercios.
"""

import csv
import dataclasses
import html
import io
import re
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from lectura_datos import AL, REFERENCIA, SIERRA, SIN_CODIGO, TALADRO
from lectura_datos_articulos import MINUSCULA
from test_lectura_contrato import _articulos_de
from test_t43_vistas import _app

AL_TEXTO = "2026-11-18T17:00:00Z"
HTMX = {"HX-Request": "true"}
ORDEN_AL = [SIERRA, TALADRO, SIN_CODIGO, REFERENCIA, MINUSCULA]
MALO = "<script>alert(1)</script>"
ESCAPADO = "&lt;script&gt;alert(1)&lt;/script&gt;"


@pytest.fixture(scope="module")
def datos():
    generador = _articulos_de("memoria")
    yield next(generador)
    generador.close()


@pytest.fixture
def hacer(tmp_path, credenciales):
    def _hacer(consultas, con_acceso=True):
        app = _app(consultas, tmp_path, credenciales)
        cabeceras = {"Authorization": f"Bearer {credenciales[1]}"} if con_acceso else {}
        return TestClient(app, headers=cabeceras, follow_redirects=False)

    return _hacer


@pytest.fixture(scope="module")
def credenciales():
    from oip.web.acceso import generar_token, linea_usuario

    token, linea_token = generar_token("lector")
    return linea_usuario("ana", "clave-sintetica-9f3"), token, linea_token


@pytest.fixture
def cliente(hacer, datos):
    return hacer(datos.consultas)


def _ids_html(texto: str) -> list[str]:
    return re.findall(r'href="/articulos/([0-9a-f-]{36})"', texto)


def _ids_api(cliente, **params) -> list[str]:
    r = cliente.get("/api/v1/articulos", params={"al": AL_TEXTO, **params})
    assert r.status_code == 200, r.text
    return [f["id"] for f in r.json()["filas"]]


# --- Lista ------------------------------------------------------------------------------------


def test_la_lista_muestra_los_articulos_visibles_a_al(cliente):
    r = cliente.get("/articulos", params={"al": AL_TEXTO})
    assert r.status_code == 200 and "<nav" in r.text
    assert _ids_html(r.text) == [str(i) for i in ORDEN_AL]
    assert 'aria-current="page">Artículos</a>' in r.text
    assert "MarcaT T-38A" in r.text and "lijadora sin marca" in r.text


def test_la_navegacion_va_en_el_orden_del_mapa(cliente):
    texto = cliente.get("/articulos").text
    nav = re.search(r'<nav class="navegacion".*?</nav>', texto, re.S).group(0)
    assert re.findall(r">([^<]+)</a>", nav) == [
        "Oportunidades",
        "Artículos",
        "Viajes",
        "Tiendas",
        "Descubiertos",
        "Revisión manual",
        "Cargas",
    ]


@pytest.mark.parametrize(
    "params",
    [
        {"q": "t-38a"},
        {"q": " MARCAT "},
        {"categoria": "electronics"},
        {"categoria": ["electronics", "tools"]},
        {"comercio": "tienda-prueba-2"},
        {"con_oportunidad": "true"},
        {"en_revision": "true"},
        {"orden": "nombre"},
        {"orden": "-descuento"},
    ],
)
def test_los_filtros_dan_lo_mismo_que_la_api(cliente, params):
    pantalla = cliente.get("/articulos", params={"al": AL_TEXTO, **params}, headers=HTMX)
    assert pantalla.status_code == 200
    assert _ids_html(pantalla.text) == _ids_api(cliente, **params)


def test_los_campos_vacios_del_formulario_no_filtran(cliente):
    vacio = {"q": "", "orden": "", "al": AL_TEXTO}
    assert _ids_html(cliente.get("/articulos", params=vacio).text) == [str(i) for i in ORDEN_AL]


def test_los_encabezados_html_son_los_del_csv(cliente):
    texto = cliente.get("/articulos", params={"al": AL_TEXTO}).text
    tabla = re.search(r'<table id="tabla-articulos">.*?</thead>', texto, re.S).group(0)
    encabezados = [html.unescape(h) for h in re.findall(r'data-clave="[^"]+"[^>]*>([^<]+)', tabla)]
    r = cliente.get("/api/v1/articulos", params={"al": AL_TEXTO, "formato": "csv"})
    primera = next(csv.reader(io.StringIO(r.text.lstrip("﻿"))))
    assert encabezados == primera


def test_exportar_csv_lleva_los_mismos_filtros_el_mismo_al_y_formato_csv(cliente):
    params = {"al": AL_TEXTO, "q": "marcat", "categoria": "tools", "con_oportunidad": "true"}
    texto = cliente.get("/articulos", params=params).text
    enlace = html.unescape(re.search(r'href="(/api/v1/articulos\?[^"]+)"', texto).group(1))
    partes = urlsplit(enlace)
    consulta = parse_qs(partes.query)
    assert consulta == {
        "q": ["marcat"],
        "categoria": ["tools"],
        "con_oportunidad": ["true"],
        "orden": ["-visto"],
        "al": [AL_TEXTO],
        "formato": ["csv"],
    }
    r = cliente.get(enlace)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")


def test_aria_sort_sigue_al_orden_y_descuento_no_tiene_columna(cliente):
    def ordenadas(orden):
        texto = cliente.get("/articulos", params={"orden": orden}).text
        return re.findall(r'data-clave="([^"]+)" aria-sort="([^"]+)"', texto)

    assert ordenadas("-visto") == [("visto", "descending")]
    assert ordenadas("nombre") == [("nombre", "ascending")]
    assert ordenadas("-descuento") == []


def test_fragmento_restauracion_de_historial_y_vary(cliente):
    fragmento = cliente.get("/articulos", headers=HTMX)
    assert "<table" in fragmento.text and "<nav" not in fragmento.text
    restaurar = cliente.get("/articulos", headers={**HTMX, "HX-History-Restore-Request": "true"})
    assert "<nav" in restaurar.text and 'class="filtros"' in restaurar.text
    completa = cliente.get("/articulos")
    assert 'id="resultados"' in completa.text and 'type="search" name="q"' in completa.text
    assert 'hx-get="/articulos"' in completa.text and 'hx-push-url="true"' in completa.text
    for r in (fragmento, restaurar, completa):
        assert r.headers["vary"] == "HX-Request, HX-History-Restore-Request"


def test_la_paginacion_lleva_al_y_el_cursor(cliente):
    texto = cliente.get("/articulos", params={"limite": "2", "al": AL_TEXTO}).text
    siguiente = html.unescape(re.search(r'rel="next" href="([^"]+)"', texto).group(1))
    consulta = parse_qs(urlsplit(siguiente).query)
    assert consulta["al"] == [AL_TEXTO] and consulta["limite"] == ["2"] and consulta["despues_de"]
    assert 'type="hidden" name="al" value="2026-11-18T17:00:00Z"' in texto


def test_sin_resultados_dice_el_estado_vacio(cliente):
    texto = cliente.get("/articulos", params={"q": "no-existe-zzz"}).text
    assert "Sin artículos con estos filtros" in texto


def test_un_parametro_ajeno_o_invalido_da_400_sin_eco(cliente):
    for params in (
        {"ajeno": "VALOR-SECRETO-1"},
        {"formato": "csv"},
        {"con_oportunidad": "VALOR-SECRETO-2"},
        {"orden": "VALOR-SECRETO-3"},
    ):
        r = cliente.get("/articulos", params=params)
        assert r.status_code == 400 and r.headers["content-type"].startswith("text/html")
        assert "VALOR-SECRETO" not in r.text and "csv" not in r.text.split("<main")[1]


# --- Ficha ------------------------------------------------------------------------------------


def _ficha(cliente, id_=SIERRA, **params):
    return cliente.get(f"/articulos/{id_}", params={"al": AL_TEXTO, **params})


def test_la_ficha_de_sierra_muestra_series_publicaciones_amazon_y_evaluaciones(cliente, datos):
    r = _ficha(cliente)
    assert r.status_code == 200
    texto = r.text
    assert "<h1>MarcaT T-38A</h1>" in texto and "Herramientas" in texto
    # DEC-357: la marca y el modelo como se leen, no la clave interna.
    assert "Marca y modelo" in texto and "MarcaT · T-38A" in texto
    assert "marcat|t-38a" not in texto
    assert "Precio por comercio (60 días)" in texto
    assert '<svg viewBox="0 0 720 260" role="img" aria-labelledby="g-titulo g-desc"' in texto
    assert 'class="serie serie-1"' in texto and 'class="serie serie-2"' in texto
    assert 'class="liquidacion"' in texto  # el último precio de tienda-prueba-2
    assert "tienda-prueba-2 · tp2-cv" in texto
    # Las referencias de la última evaluación como líneas punteadas.
    assert texto.count('<g class="referencia">') == 2  # $119.00 (dos) y $109.00
    assert "<summary>Ver los valores</summary>" in texto
    # Publicaciones, Amazon, venta local y evaluaciones.
    detalle = datos.consultas.articulo(SIERRA, AL)
    for p in detalle.publicaciones:
        assert p.precio.texto in texto
    assert "Existencia limitada" in texto and 'class="ins ins-aviso"' in texto
    assert 'id="tabla-amazon"' in texto and "$115.00" in texto and "11000" in texto
    assert "$1,500.00" in texto and "$86.71" in texto and "MSRP (fabricante)" in texto
    for e in detalle.evaluaciones:
        assert f'href="/evaluaciones/{e.id}"' in texto
    assert 'aria-current="page">Artículos</a>' in texto


def test_el_orden_de_los_bloques_es_el_del_mapa(cliente):
    texto = _ficha(cliente).text
    ids = [
        "precio-por-comercio",
        "publicaciones",
        "disponibilidad-en-el-tiempo",
        "amazon",
        "venta-local",
        "evaluaciones-del-articulo",
    ]
    posiciones = [texto.index(f'<h2 id="{i}"') for i in ids]
    assert posiciones == sorted(posiciones)


def test_rango_30_cambia_el_titulo_y_los_enlaces_de_rango_conservan_al_y_comercio(cliente):
    texto = _ficha(cliente, rango="30", comercio="tienda-prueba").text
    assert "Precio por comercio (30 días)" in texto
    assert "Precio por comercio, 30 días" in texto
    enlaces = re.findall(r'<a href="(/articulos/[^"]+rango=[^"]+)"([^>]*)>(\d+) días</a>', texto)
    assert [e[2] for e in enlaces] == ["7", "30", "60", "90"]
    for href, atributos, dias in enlaces:
        consulta = parse_qs(urlsplit(html.unescape(href)).query)
        assert consulta == {"comercio": ["tienda-prueba"], "rango": [dias], "al": [AL_TEXTO]}
        assert ('aria-current="page"' in atributos) == (dias == "30")
    assert '<option value="tienda-prueba" selected>' in texto


def test_el_comercio_filtra_las_series(cliente):
    texto = _ficha(cliente, comercio="tienda-prueba-2").text
    assert 'class="serie serie-1"' in texto and 'class="serie serie-2"' not in texto


def test_un_rango_corto_sin_puntos_dice_sin_precios(hacer, datos):
    class SinPrecios:
        def __getattr__(self, nombre):
            return getattr(datos.consultas, nombre)

        def precios(self, *args, **kwargs):
            return ()

        def disponibilidad(self, *args, **kwargs):
            return ()

        def amazon(self, *args, **kwargs):
            return ()

    texto = _ficha(hacer(SinPrecios())).text
    assert "Sin precios en este rango" in texto and "<svg" not in texto
    assert texto.count("Sin datos en este rango") == 2  # disponibilidad y Amazon


@pytest.mark.parametrize("params", [{"rango": "15"}, {"rango": "VALOR-SECRETO-4"}, {"x": "1"}])
def test_un_rango_invalido_o_un_parametro_ajeno_da_400_sin_eco(cliente, params):
    r = _ficha(cliente, **params)
    assert r.status_code == 400 and "VALOR-SECRETO" not in r.text and ">15<" not in r.text


def test_un_comercio_fuera_de_la_configuracion_da_400_sin_eco(cliente):
    r = _ficha(cliente, comercio="VALOR-SECRETO-5")
    assert r.status_code == 400 and "VALOR-SECRETO" not in r.text


@pytest.mark.parametrize("malo", ["no-es-un-uuid-ZZZ", str(UUID(int=0xDEAD))])
def test_un_id_mal_formado_o_inexistente_da_404(cliente, malo):
    r = cliente.get(f"/articulos/{malo}")
    assert r.status_code == 404 and "No encontrado" in r.text and malo not in r.text


def test_un_articulo_que_no_es_visible_a_al_da_404(cliente):
    r = cliente.get(f"/articulos/{SIERRA}", params={"al": "2020-01-01T00:00:00Z"})
    assert r.status_code == 404


class _Malicioso:
    """Las consultas en memoria, con un nombre de artículo, una sucursal y un enlace hostiles."""

    def __init__(self, consultas):
        self._consultas = consultas

    def __getattr__(self, nombre):
        return getattr(self._consultas, nombre)

    def articulo(self, id_, al):
        d = self._consultas.articulo(id_, al)
        publicaciones = tuple(
            dataclasses.replace(p, sucursal=MALO, enlace="javascript:alert(1)")
            for p in d.publicaciones
        )
        return dataclasses.replace(d, nombre=MALO, publicaciones=publicaciones)

    def precios(self, *args):
        return tuple(dataclasses.replace(s, sucursal=MALO) for s in self._consultas.precios(*args))

    def articulos(self, *args):
        pagina = self._consultas.articulos(*args)
        return dataclasses.replace(
            pagina, filas=tuple(dataclasses.replace(f, nombre=MALO) for f in pagina.filas)
        )


def test_un_nombre_o_una_etiqueta_con_script_sale_escapado(hacer, datos):
    cliente = hacer(_Malicioso(datos.consultas))
    ficha = _ficha(cliente).text
    assert "<script>alert" not in ficha
    assert f"<title>{ESCAPADO} · OIP</title>" in ficha
    assert f"<h1>{ESCAPADO}</h1>" in ficha
    desc = re.search(r'<desc id="g-desc">(.*?)</desc>', ficha, re.S).group(1)
    assert f"tienda-prueba · {ESCAPADO}" in desc
    assert re.search(rf'class="etiqueta-serie"[^>]*>tienda-prueba · {re.escape(ESCAPADO)}<', ficha)
    valores = re.search(r'<table id="tabla-valores-grafica">.*?</table>', ficha, re.S).group(0)
    assert f"tienda-prueba · {ESCAPADO}" in valores
    lista = cliente.get("/articulos").text
    assert ESCAPADO in lista and "<script>alert" not in lista


def test_un_enlace_que_no_es_http_no_se_pinta_como_enlace(hacer, datos):
    ficha = _ficha(hacer(_Malicioso(datos.consultas))).text
    assert "javascript:" not in ficha and "Ver en el comercio</a>" not in ficha
    buena = _ficha(hacer(datos.consultas)).text
    assert 'rel="noopener noreferrer" target="_blank">Ver en el comercio</a>' in buena


def test_sin_sesion_la_lista_y_la_ficha_redirigen_a_entrar(hacer, datos):
    cliente = hacer(datos.consultas, con_acceso=False)
    for ruta in ("/articulos", f"/articulos/{SIERRA}"):
        r = cliente.get(ruta)
        assert r.status_code == 303 and r.headers["location"] == "/entrar"


def test_la_ficha_no_lleva_script_ni_estilos_en_linea_ni_colores(cliente):
    texto = _ficha(cliente).text
    svg = re.search(r"<svg.*?</svg>", texto, re.S).group(0)
    assert not re.search(r"\s(fill|stroke|style|on[a-z]+)\s*=", svg)
    assert "<script" not in svg
    assert texto.count("<script") == 1  # solo htmx.min.js


# --- Búsquedas del artículo (DEC-357) ------------------------------------------------------


def test_dec357_la_ficha_lleva_busquedas_junto_a_cada_identificador(cliente, datos):
    texto = html.unescape(_ficha(cliente).text)
    dominio = datos.consultas.dominio_ficha_amazon()
    assert "https://www.google.com/search?q=MarcaT+T-38A" in texto
    if dominio is not None:
        assert f"https://www.{dominio}/s?k=MarcaT+T-38A" in texto
    assert "Identificación: Confirmada" in texto and "confirmed" not in texto
    detalle = datos.consultas.articulo(SIERRA, AL)
    for i in detalle.identificadores:
        if i.clase.codigo == "gtin":
            codigo = i.valor.lstrip("0").rjust(12, "0")
            assert f"<dd>{codigo}" in texto
            assert f"https://www.google.com/search?q={codigo}" in texto


def test_dec357_la_lista_lleva_el_comercio_y_el_atajo_buscar(cliente):
    texto = html.unescape(cliente.get("/articulos", params={"al": AL_TEXTO}).text)
    assert 'class="enlaces-externos"' in texto
    assert "Buscar ↗" in texto
    assert "https://www.google.com/search?q=" in texto
    for enlace in re.findall(r'<span class="enlaces-externos">(.*?)</span>', texto, re.S):
        for href in re.findall(r'href="([^"]+)"', enlace):
            assert href.startswith(("http://", "https://"))


def test_dec357_el_detalle_ofrece_buscar_sin_ficha_de_amazon(cliente, datos):
    detalle = datos.consultas.articulo(SIERRA, AL)
    id_ = detalle.evaluaciones[0].id
    texto = html.unescape(cliente.get(f"/evaluaciones/{id_}", params={"al": AL_TEXTO}).text)
    assert "Buscar en Google ↗" in texto
    evaluacion = datos.consultas.evaluacion(id_, al=AL)
    if evaluacion.enlace_amazon is None and datos.consultas.dominio_ficha_amazon():
        assert "Buscar en Amazon ↗" in texto
    elif evaluacion.enlace_amazon is not None:
        assert "Ver en Amazon ↗" in texto and "Buscar en Amazon ↗" not in texto
