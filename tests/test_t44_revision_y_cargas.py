"""Pruebas de T44 de req-2026-0001-c-tablero: Revisión manual (44.1) y Cargas (44.2).

Con los datos de ``lectura_datos`` en memoria y, donde hace falta, un doble de ``ConsultasLectura``
escrito aquí. Datos sintéticos; nada consulta comercios y ningún secreto sale en una aserción.
"""

import csv
import io
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from lectura_datos import B5
from oip.lectura.columnas import COLUMNAS_REVISION, encabezados_csv
from oip.lectura.formato import Codigo, Momento
from oip.lectura.modelos import FilaRevision, Pagina
from oip.web.acceso import generar_token, linea_usuario
from test_lectura_contrato import _lectura_de
from test_t42_api import CLAVE
from test_t43_vistas import HTMX, ZONA, _app, _canal, _momento

AL_TEXTO = "2026-11-18T17:00:00Z"
RESTAURAR = {**HTMX, "HX-History-Restore-Request": "true"}
VARY = "HX-Request, HX-History-Restore-Request"


@pytest.fixture(scope="module")
def credenciales():
    token, linea_token = generar_token("lector")
    return linea_usuario("ana", CLAVE), token, linea_token


@pytest.fixture
def memoria(tmp_path, credenciales):
    """La app sobre los datos de ``lectura_datos`` en memoria."""
    (lectura,) = list(_lectura_de("memoria"))
    app = _app(lectura.consultas, tmp_path, credenciales)
    cabeceras = {"Authorization": f"Bearer {credenciales[1]}"}
    return TestClient(app, headers=cabeceras, follow_redirects=False)


class _Tabla(HTMLParser):
    """Los encabezados (``data-clave`` y texto) y las celdas de la primera tabla."""

    def __init__(self):
        super().__init__()
        self.titulos: list[dict] = []
        self.celdas: dict[str, str] = {}  # por data-encabezado, con los espacios normalizados
        self._clave = ""
        self._tablas = 0
        self._th: dict | None = None
        self._sub = False
        self._td = False

    def handle_starttag(self, etiqueta, atributos):
        a = dict(atributos)
        if etiqueta == "table":
            self._tablas += 1
        elif etiqueta == "th" and self._tablas == 1:
            self._th = {
                "clave": a["data-clave"],
                "texto": "",
                "subs": [],
                "aria": a.get("aria-sort"),
            }
            self.titulos.append(self._th)
        elif etiqueta == "span" and self._th is not None and a.get("class") == "sub":
            self._sub = True
            self._th["subs"].append("")
        elif etiqueta == "td" and self._tablas == 1:
            self._td = True
            self._clave = a["data-encabezado"]
            self.celdas[self._clave] = ""

    def handle_endtag(self, etiqueta):
        if etiqueta == "th":
            self._th = None
        elif etiqueta == "span":
            self._sub = False
        elif etiqueta == "td":
            self._td = False

    def handle_data(self, datos):
        if self._th is not None:
            if self._sub:
                self._th["subs"][-1] += datos
            else:
                self._th["texto"] += datos
        elif self._td:
            self.celdas[self._clave] = " ".join(f"{self.celdas[self._clave]} {datos}".split())

    def planos(self) -> list[str]:
        """Encabezados aplanados como en el CSV, sin la columna ``enlace`` (solo de pantalla)."""
        salida = []
        for t in self.titulos:
            if t["clave"] == "enlace":
                continue
            base = t["texto"].strip()
            salida += [f"{base} {s.strip()}" for s in t["subs"]] if t["subs"] else [base]
        return salida


def _tabla(texto: str) -> _Tabla:
    lector = _Tabla()
    lector.feed(texto)
    return lector


def _csv(cliente, ruta, **params):
    r = cliente.get(ruta, params=params)
    assert r.status_code == 200
    return list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"), newline="")))


# --- 44.1 Revisión manual ---------------------------------------------------------------------


def test_revision_muestra_b5_con_el_estado_y_el_nivel_calculado_de_cada_canal(memoria):
    r = memoria.get("/revision-manual", params={"al": AL_TEXTO})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert f"/evaluaciones/{B5}" in r.text and "1 en esta página" in r.text
    tabla = _tabla(r.text)
    claves = [t["clave"] for t in tabla.titulos]
    assert claves[claves.index("nivel_calculado") + 1 : claves.index("nivel_calculado") + 3] == [
        "amazon",
        "local",
    ]
    fila = tabla.celdas
    assert fila["Nivel calculado"] == "Muy recomendable"
    for canal in ("Amazon", "Venta local"):
        assert fila[canal] == "Disponible Muy recomendable"  # estado y nivel calculado
    assert "Coincidencia no confirmada" in r.text
    assert fila["Desde"] and fila["Qué la resolvería"] != "—"


def test_los_encabezados_html_son_los_del_csv_y_los_de_la_api(memoria):
    html = memoria.get("/revision-manual", params={"al": AL_TEXTO}).text
    esperados = encabezados_csv(COLUMNAS_REVISION)
    assert _tabla(html).planos() == esperados
    assert _csv(memoria, "/api/v1/revision-manual", al=AL_TEXTO, formato="csv")[0] == esperados
    assert "Amazon estado" in esperados and "Venta local nivel calculado" in esperados


def test_el_csv_de_revision_trae_el_estado_con_sus_causas_y_el_nivel_calculado(memoria):
    encabezados, *filas = _csv(memoria, "/api/v1/revision-manual", al=AL_TEXTO, formato="csv")
    (fila,) = filas
    assert fila[encabezados.index("Amazon estado")] == "Disponible"
    assert fila[encabezados.index("Venta local nivel calculado")] == "Muy recomendable"


def test_un_filtro_de_motivo_que_excluye_a_b5_deja_la_pantalla_vacia(memoria):
    r = memoria.get("/revision-manual", params={"al": AL_TEXTO, "motivo": "VENDEDOR EXTERNO"})
    assert "Nada en revisión manual" in r.text and "<table" not in r.text
    assert "0 en esta página" in r.text
    incluye = memoria.get(
        "/revision-manual", params={"al": AL_TEXTO, "motivo": "COINCIDENCIA NO CONFIRMADA"}
    )
    assert f"/evaluaciones/{B5}" in incluye.text


def test_el_orden_por_omision_marca_nivel_calculado_y_el_select_ofrece_los_tres(memoria):
    texto = memoria.get("/revision-manual", params={"al": AL_TEXTO}).text
    assert re.findall(r'data-clave="(\w+)" aria-sort="(\w+)"', texto) == [
        ("nivel_calculado", "ascending")
    ]
    assert '<option value="nivel_calculado,desde" selected>' in texto
    assert '<option value="desde">' in texto and '<option value="-evaluada">' in texto
    reciente = memoria.get("/revision-manual", params={"orden": "-evaluada", "al": AL_TEXTO}).text
    assert re.findall(r'data-clave="(\w+)" aria-sort="(\w+)"', reciente) == [
        ("evaluada", "descending")
    ]


def test_exportar_csv_lleva_los_mismos_filtros_el_mismo_al_y_formato_csv(memoria):
    texto = memoria.get(
        "/revision-manual",
        params={
            "al": AL_TEXTO,
            "motivo": "COINCIDENCIA NO CONFIRMADA",
            "canal_por_revisar": "amazon",
        },
    ).text
    (href,) = re.findall(r'<a class="boton" href="([^"]+)">Exportar CSV</a>', texto)
    destino = urlsplit(href.replace("&amp;", "&"))
    consulta = parse_qs(destino.query)
    assert destino.path == "/api/v1/revision-manual"
    assert consulta["formato"] == ["csv"] and consulta["al"] == [AL_TEXTO]
    assert consulta["motivo"] == ["COINCIDENCIA NO CONFIRMADA"]
    assert consulta["canal_por_revisar"] == ["amazon"]
    assert 'name="al" value="2026-11-18T17:00:00Z"' in texto


def test_fragmento_con_hx_request_y_pagina_completa_al_restaurar_el_historial(memoria):
    fragmento = memoria.get("/revision-manual", params={"al": AL_TEXTO}, headers=HTMX)
    completa = memoria.get("/revision-manual", params={"al": AL_TEXTO}, headers=RESTAURAR)
    normal = memoria.get("/revision-manual", params={"al": AL_TEXTO})
    assert "<table" in fragmento.text and "<nav" not in fragmento.text
    assert "<nav" in completa.text and 'id="resultados"' in completa.text
    assert "<nav" in normal.text
    for r in (fragmento, completa, normal):
        assert r.headers["vary"] == VARY
    assert 'aria-current="page">Revisión manual</a>' in normal.text


def test_sin_sesion_redirige_a_entrar(tmp_path, credenciales):
    (lectura,) = list(_lectura_de("memoria"))
    cliente = TestClient(_app(lectura.consultas, tmp_path, credenciales), follow_redirects=False)
    r = cliente.get("/revision-manual")
    assert r.status_code == 303 and r.headers["location"] == "/entrar"


def test_parametro_ajeno_o_valor_invalido_dan_400_html_sin_eco(memoria):
    for params in (
        {"ajeno": "VALOR-SECRETO-1"},
        {"motivo": "VALOR-SECRETO-2"},
        {"comercio": "VALOR-SECRETO-3"},
        {"canal_por_revisar": "VALOR-SECRETO-4"},
        {"orden": "VALOR-SECRETO-5"},
        {"formato": "csv"},
    ):
        r = memoria.get("/revision-manual", params=params)
        assert r.status_code == 400 and r.headers["content-type"].startswith("text/html")
        assert "VALOR-SECRETO" not in r.text


class Doble:
    """Un ``ConsultasLectura`` con solo la revisión manual, con las filas que se le den."""

    def __init__(self, filas):
        self.filas = tuple(filas)

    def comercios(self):
        return (Codigo.de_comercio("homedepot"),)

    def revision_manual(self, filtro, orden, pagina, al):
        return Pagina(filas=self.filas, al=Momento.desde(al, ZONA, al), siguiente=None)


def _fila_de_revision(**cambios) -> FilaRevision:
    datos = {
        "id": UUID(int=0xB001),
        "producto": "Sierra sin datos (demo)",
        "comercio": Codigo.de_comercio("homedepot"),
        "sucursal": None,
        "precio": None,
        "motivo_principal": None,
        "motivos": (),
        "marcas": (),
        "nivel_calculado": None,
        "canales_por_revisar": (),
        "amazon": None,
        "local": _canal_local(),
        "que_la_resolveria": None,
        "desde": _momento(5),
        "evaluada": _momento(1),
        "enlace_comercio": "https://tienda.example.com/p/9",
    }
    return FilaRevision(**{**datos, **cambios})


def _canal_local():
    from oip.catalogos import Canal

    return _canal(Canal.LOCAL)


def test_sin_que_la_resolveria_ni_precio_ni_canal_se_pinta_la_raya(tmp_path, credenciales):
    app = _app(Doble([_fila_de_revision()]), tmp_path, credenciales)
    cliente = TestClient(
        app, headers={"Authorization": f"Bearer {credenciales[1]}"}, follow_redirects=False
    )
    tabla = _tabla(cliente.get("/revision-manual").text)
    fila = tabla.celdas
    assert fila["Qué la resolvería"] == "—" and fila["Precio"] == "—"
    assert fila["Amazon"] == "— —"


def test_un_enlace_que_no_es_http_no_se_pinta_en_ver_en_el_comercio(tmp_path, credenciales):
    def pantalla(enlace):
        app = _app(Doble([_fila_de_revision(enlace_comercio=enlace)]), tmp_path, credenciales)
        cliente = TestClient(app, headers={"Authorization": f"Bearer {credenciales[1]}"})
        return cliente.get("/revision-manual").text

    for malo in ("javascript:alert(1)", "data:text/html,x", "//evil.example.com"):
        texto = pantalla(malo)
        assert malo not in texto and 'target="_blank"' not in texto
        assert 'data-encabezado="Ver en el comercio"><span class="ausente">—</span>' in texto
    bueno = pantalla("https://tienda.example.com/p/9")
    assert (
        'href="https://tienda.example.com/p/9" rel="noopener noreferrer" target="_blank"' in bueno
    )
