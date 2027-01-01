"""Pruebas de T48 (48.2) de req-2026-0001-c-tablero, con la forma de DEC-360: la lista y la ficha
de Artículos (CMP-38).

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
from oip.lectura.columnas import COLUMNAS_ARTICULOS, encabezados_csv
from pantalla import activa, exportar, menu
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
    assert activa(r.text) == "Artículos"
    assert "MarcaT T-38A" in r.text and "lijadora sin marca" in r.text
    # El nombre que le da el comercio va bajo la marca y el modelo.
    assert "Sierra circular sintética" in r.text


def test_la_navegacion_va_en_el_orden_del_mapa(cliente):
    assert [nombre for _, nombre in menu(cliente.get("/articulos").text)] == [
        "Inicio",  # DEC-360
        "Oportunidades",
        "Artículos",
        "Viajes",
        "Tiendas",
        "Descubiertos",
        "Solicitudes",  # T74 (parte D)
        "Compras",  # T85
        "Revisión manual",
        "Cargas",
        "Configuración",  # DEC-361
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


def test_la_pantalla_lleva_sus_columnas_y_el_csv_las_del_contrato(cliente):
    texto = cliente.get("/articulos", params={"al": AL_TEXTO}).text
    tabla = re.search(r'<table id="tabla-articulos">.*?</thead>', texto, re.S).group(0)
    assert re.findall(r'data-clave="[^"]+"[^>]*>([^<]+)', tabla) == [
        "Artículo",
        "Más barato",
        "Comercios",
        "Disponibilidad",
        "Última evaluación",
        "Visto",
    ]
    r = cliente.get("/api/v1/articulos", params={"al": AL_TEXTO, "formato": "csv"})
    primera = next(csv.reader(io.StringIO(r.text.lstrip("﻿"))))
    assert primera == encabezados_csv(COLUMNAS_ARTICULOS)  # CTR-10, sin cambio (DEC-356)


def test_exportar_csv_lleva_los_mismos_filtros_el_mismo_al_y_formato_csv(cliente):
    params = {"al": AL_TEXTO, "q": "marcat", "categoria": "tools", "con_oportunidad": "true"}
    enlace, _ = exportar(cliente.get("/articulos", params=params).text)
    partes = urlsplit(enlace)
    assert partes.path == "/api/v1/articulos"
    consulta = parse_qs(partes.query)
    assert consulta == {
        "q": ["marcat"],
        "categoria": ["tools"],
        "con_oportunidad": ["true"],
        "origen": ["ofertas"],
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
    # Filtrar cambia la dirección sin llenar el historial del navegador.
    assert 'hx-get="/articulos"' in completa.text and 'hx-replace-url="true"' in completa.text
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
    assert '<p class="subtitulo">Sierra circular sintética</p>' in texto
    assert "Marca y modelo" in texto and "marcat|t-38a" in texto
    assert "Precio por comercio (60 días)" in texto
    assert 'role="group" aria-labelledby="g-titulo g-desc"' in texto
    assert 'class="serie serie-1"' in texto and 'class="serie serie-2"' in texto
    assert 'class="marca-punto liquidacion"' in texto  # el último precio de tienda-prueba-2
    assert "tienda-prueba-2 · tp2-cv" in texto
    # Las referencias de la última evaluación como líneas punteadas.
    trazo = re.search(r'<svg class="grafica-trazo".*?<svg class="grafica-nombres"', texto, re.S)
    assert trazo.group(0).count('<g class="referencia">') == 2  # $119.00 (dos) y $109.00
    assert "<summary>Ver los valores</summary>" in texto
    # Publicaciones, Amazon, venta local y evaluaciones.
    detalle = datos.consultas.articulo(SIERRA, AL)
    for p in detalle.publicaciones:
        assert p.precio.texto in texto
    assert "Existencia limitada" in texto and 'class="ins ins-aviso"' in texto
    assert 'id="tabla-amazon"' in texto and "$115.00" in texto and "11,000" in texto
    assert "$1,500.00" in texto and "$86.71" in texto and "MSRP (fabricante)" in texto
    for e in detalle.evaluaciones:
        assert f'href="/evaluaciones/{e.id}"' in texto
    assert activa(texto) == "Artículos"


def test_la_ficha_abre_con_lo_que_decide_una_compra(cliente):
    texto = _ficha(cliente).text
    cifras = re.search(r'<dl class="heroe-cifras">.*?</dl>', texto, re.S).group(0)
    assert re.findall(r'<dt>([^<]+)</dt><dd><span class="cifra-valor[^"]*">([^<]+)<', cifras) == [
        ("Más barato hoy", "$27.00"),
        ("Precio habitual", "$119.00"),
        ("Mercado hoy", "$119.00"),
        ("Mínimo en Amazon", "$109.00"),
    ]
    assert "tienda-prueba-2 · tp2-cv" in cifras  # dónde está más barato
    assert '<span class="ins nivel-2 ins-grande">Muy recomendable</span>' in cifras


def test_cada_punto_de_la_grafica_se_puede_senalar_y_enfocar(cliente):
    """El globo sale al pasar el ratón y con el teclado; los mismos valores van en la tabla."""
    texto = _ficha(cliente).text
    puntos = re.findall(
        r'<svg class="punto[^"]*" [^>]*tabindex="0" role="img" aria-label="([^"]+)"', texto
    )
    assert len(puntos) == 5
    assert "tienda-prueba-2 · tp2-cv: $27.00 · 18 nov 2026, 08:00 (liquidación)" in puntos
    assert texto.count('<circle class="toque" r="14"/>') == 5  # se toca fácil: 28 px
    valores = re.search(r'<table id="tabla-valores-grafica">.*?</table>', texto, re.S).group(0)
    assert valores.count("<tr>") == 1 + 5 + 2  # encabezado, puntos y referencias


def test_la_disponibilidad_va_en_una_franja_por_publicacion_con_su_texto(cliente):
    texto = _ficha(cliente).text
    franjas = re.findall(r'<svg class="banda" role="img" aria-label="([^"]+)"', texto)
    assert len(franjas) == 3
    assert franjas[2] == (
        "tienda-prueba-2 · tp2-cv: Agotado desde 17 nov 2026, 03:00; "
        "Existencia limitada desde 18 nov 2026, 08:00"
    )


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
    assert "Sin precios en este rango" in texto and '<figure class="grafica-marco">' not in texto
    assert '<svg class="banda"' not in texto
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
    assert re.search(
        rf'class="etiqueta-serie"[^>]*><tspan class="cifra">[^<]+</tspan> tienda-prueba · '
        rf"{re.escape(ESCAPADO)}<",
        ficha,
    )
    valores = re.search(r'<table id="tabla-valores-grafica">.*?</table>', ficha, re.S).group(0)
    assert f"tienda-prueba · {ESCAPADO}" in valores
    lista = cliente.get("/articulos").text
    assert ESCAPADO in lista and "<script>alert" not in lista


def test_un_enlace_que_no_es_http_no_se_pinta_como_enlace(hacer, datos):
    ficha = _ficha(hacer(_Malicioso(datos.consultas))).text
    assert "javascript:" not in ficha and "Ver en el comercio" not in ficha
    buena = _ficha(hacer(datos.consultas)).text
    assert 'rel="noopener noreferrer" target="_blank">Ver en el comercio ↗</a>' in buena


def test_sin_sesion_la_lista_y_la_ficha_redirigen_a_entrar(hacer, datos):
    cliente = hacer(datos.consultas, con_acceso=False)
    for ruta in ("/articulos", f"/articulos/{SIERRA}"):
        r = cliente.get(ruta)
        assert r.status_code == 303 and r.headers["location"] == "/entrar"


def test_la_ficha_no_lleva_script_ni_estilos_en_linea_ni_colores(cliente):
    texto = _ficha(cliente).text
    dibujos = re.search(r"<figure.*?</figure>", texto, re.S).group(0) + "".join(
        re.findall(r'<svg class="banda".*?</svg>', texto, re.S)
    )
    assert not re.search(r"\s(fill|stroke|style|on[a-z]+)\s*=", dibujos)
    assert "<script" not in dibujos
    assert re.findall(r'<script src="/estaticos/([a-z.]+)', texto) == ["htmx.min.js", "busqueda.js"]
    assert texto.count("<script") == 2
