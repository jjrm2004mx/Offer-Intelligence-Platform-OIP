"""Pruebas de T44 de req-2026-0001-c-tablero: Revisión manual (44.1) y Cargas (44.2).

Con los datos de ``lectura_datos`` en memoria y, donde hace falta, un doble de ``ConsultasLectura``
escrito aquí. Datos sintéticos; nada consulta comercios y ningún secreto sale en una aserción.
"""

import csv
import html
import io
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from lectura_datos import B5, CARGA_1, CARGA_2
from oip.lectura import textos
from oip.lectura.columnas import COLUMNAS_REVISION, encabezados_csv
from oip.lectura.formato import Codigo, Momento
from oip.lectura.modelos import FilaRevision, Pagina
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria
from oip.web.acceso import generar_token, linea_usuario
from pantalla import activa, exportar
from test_lectura_contrato import _lectura_de
from test_t22_tester import (
    CONFIG,
    GTIN_SIERRA,
    SIERRA,
    T0,
    Carga,
    _historial_b1,
    _obs,
    _oferta_b1,
)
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

    def nombres(self) -> list[str]:
        return [t["texto"].strip() for t in self.titulos]


def _tabla(texto: str) -> _Tabla:
    lector = _Tabla()
    lector.feed(texto)
    return lector


def _csv(cliente, ruta, **params):
    r = cliente.get(ruta, params=params)
    assert r.status_code == 200
    return list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"), newline="")))


# --- 44.1 Revisión manual ---------------------------------------------------------------------


def test_revision_muestra_b5_con_su_motivo_que_la_resolveria_y_lo_que_ganaria(memoria):
    r = memoria.get("/revision-manual", params={"al": AL_TEXTO})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert f"/evaluaciones/{B5}" in r.text and "1 en esta página" in r.text
    fila = _tabla(r.text).celdas
    assert fila["Si se resuelve"] == "Muy recomendable"
    assert fila["Por qué está aquí"] == (
        "Coincidencia no confirmada Confirmar el código de barras o el modelo y la marca"
    )
    # Primero el canal en que más gana; el otro, abajo.
    assert fila["Ganaría por unidad"] == "$50.29 en venta local $44.73 en Amazon"
    assert fila["Desde"] == "hace 1 h"


def test_la_pantalla_lleva_sus_columnas_y_el_csv_y_la_api_las_del_contrato(memoria):
    """DEC-356 y DEC-360: la pantalla muestra lo que se decide de un vistazo; el CSV sigue con
    todas las columnas de CTR-10."""
    html = memoria.get("/revision-manual", params={"al": AL_TEXTO}).text
    assert _tabla(html).nombres() == [
        "Producto",
        "Precio",
        "Por qué está aquí",
        "Si se resuelve",
        "Ganaría por unidad",
        "Desde",
    ]
    esperados = encabezados_csv(COLUMNAS_REVISION)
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
    assert "en esta página" not in r.text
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
        ("desde", "descending")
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
    href, _ = exportar(texto)
    destino = urlsplit(href)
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
    assert activa(normal.text) == "Revisión manual"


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
    fila = _tabla(cliente.get("/revision-manual").text).celdas
    assert fila["Precio"] == fila["Por qué está aquí"] == "—"
    assert fila["Si se resuelve"] == "Sin nivel"
    # Sin Amazon, solo la venta local.
    assert fila["Ganaría por unidad"] == "$52.27 en venta local"


def test_un_enlace_que_no_es_http_no_se_pinta(tmp_path, credenciales):
    def pantalla(enlace):
        app = _app(Doble([_fila_de_revision(enlace_comercio=enlace)]), tmp_path, credenciales)
        cliente = TestClient(app, headers={"Authorization": f"Bearer {credenciales[1]}"})
        return cliente.get("/revision-manual").text

    for malo in ("javascript:alert(1)", "data:text/html,x", "//evil.example.com"):
        texto = pantalla(malo)
        assert malo not in texto and 'title="Ver en el comercio"' not in texto
        assert "Home Depot" in texto  # el comercio se dice, sin enlace
    bueno = pantalla("https://tienda.example.com/p/9")
    assert (
        'href="https://tienda.example.com/p/9" rel="noopener noreferrer" target="_blank"' in bueno
    )


# --- 44.2 Cargas ------------------------------------------------------------------------------

_CELDA = re.compile(r'data-encabezado="([^"]+)"[^>]*>(.*?)</td>', re.S)
_ETIQUETAS = re.compile(r"<[^>]+>")


def _filas_de_cargas(texto: str) -> dict[str, dict[str, str]]:
    """Cada fila de la tabla de cargas por su archivo: encabezado -> texto de la celda."""
    filas = {}
    for fila in texto.split('<tr class="abre">')[1:]:
        celdas = {
            e: " ".join(html.unescape(_ETIQUETAS.sub(" ", c)).split())
            for e, c in _CELDA.findall(fila)
        }
        (archivo,) = re.findall(r'<a class="producto" [^>]*>([^<]+)</a>', fila)
        filas[archivo] = celdas
    return filas


def test_cargas_lista_las_dos_con_sus_conteos_y_enlaza_el_archivo(memoria):
    r = memoria.get("/cargas", params={"al": AL_TEXTO})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    filas = _filas_de_cargas(r.text)
    assert list(filas) == ["t38-dos.csv", "t38-uno.jsonl"]  # la más reciente primero
    uno, dos = filas["t38-uno.jsonl"], filas["t38-dos.csv"]
    assert (uno["Cargados"], uno["Rechazados"], uno["Duplicados"]) == ("1", "2", "0")
    assert (dos["Cargados"], dos["Rechazados"], dos["Duplicados"]) == ("4", "0", "1")
    assert f'href="/cargas/{CARGA_1}"' in r.text and f'href="/cargas/{CARGA_2}"' in r.text
    assert uno["Archivo"] == "t38-uno.jsonl JSONL"
    assert dos["Archivo"] == "t38-dos.csv CSV Precio de lista (MSRP)"
    assert uno["Cuándo"] == "hace 5 h tardó 1 h" and dos["Cuándo"] == "hace 3 h tardó 1 h"
    assert activa(r.text) == "Cargas"
    assert "aria-sort" not in r.text


def test_cargas_con_rechazos_formato_y_fechas_sueltas_con_la_zona(memoria):
    def archivos(**params):
        texto = memoria.get("/cargas", params={"al": AL_TEXTO, **params}).text
        return list(_filas_de_cargas(texto))

    assert archivos(con_rechazos="true") == ["t38-uno.jsonl"]
    assert archivos(formato_archivo="csv") == ["t38-dos.csv"]
    assert archivos(formato_archivo=["csv", "jsonl"]) == ["t38-dos.csv", "t38-uno.jsonl"]
    # Las dos cargas empiezan el 18 de nov. en Tijuana (04:00 y 06:00).
    assert len(archivos(desde="2026-11-18", hasta="2026-11-18")) == 2
    assert archivos(desde="2026-11-19") == [] and archivos(hasta="2026-11-17") == []
    assert archivos(desde="2026-11-18T13:00:00Z") == ["t38-dos.csv"]
    vacio = memoria.get("/cargas", params={"al": AL_TEXTO, "desde": "2026-11-19"}).text
    assert "Sin cargas con estos filtros" in vacio and "<table" not in vacio


def test_cargas_exportar_csv_lleva_los_mismos_filtros_el_mismo_al_y_formato_csv(memoria):
    texto = memoria.get(
        "/cargas", params={"al": AL_TEXTO, "con_rechazos": "true", "formato_archivo": "jsonl"}
    ).text
    href, _ = exportar(texto)
    destino = urlsplit(href)
    consulta = parse_qs(destino.query)
    assert destino.path == "/api/v1/cargas"
    assert consulta == {
        "con_rechazos": ["true"],
        "formato_archivo": ["jsonl"],
        "al": [AL_TEXTO],
        "formato": ["csv"],
    }
    assert 'name="al" value="2026-11-18T17:00:00Z"' in texto
    assert 'name="con_rechazos" value="true" checked' in texto


def test_cargas_fragmento_pagina_completa_y_vary(memoria):
    fragmento = memoria.get("/cargas", params={"al": AL_TEXTO}, headers=HTMX)
    completa = memoria.get("/cargas", params={"al": AL_TEXTO}, headers=RESTAURAR)
    assert "<table" in fragmento.text and "<nav" not in fragmento.text
    assert "<nav" in completa.text and 'id="resultados"' in completa.text
    for r in (fragmento, completa, memoria.get("/cargas")):
        assert r.headers["vary"] == VARY


def test_cargas_siguiente_conserva_al_y_los_filtros(memoria):
    texto = memoria.get("/cargas", params={"al": AL_TEXTO, "limite": "1"}).text
    (href,) = re.findall(r'<a class="boton" rel="next" href="([^"]+)"', texto)
    consulta = parse_qs(urlsplit(html.unescape(href)).query)
    assert consulta["al"] == [AL_TEXTO] and consulta["limite"] == ["1"] and consulta["despues_de"]
    siguiente = memoria.get(html.unescape(href))
    assert list(_filas_de_cargas(siguiente.text)) == ["t38-uno.jsonl"]


def test_cargas_sin_sesion_y_parametros_malos(tmp_path, credenciales, memoria):
    (lectura,) = list(_lectura_de("memoria"))
    anonimo = TestClient(_app(lectura.consultas, tmp_path, credenciales), follow_redirects=False)
    for ruta in ("/cargas", f"/cargas/{CARGA_1}", "/revision-manual"):
        r = anonimo.get(ruta)
        assert r.status_code == 303 and r.headers["location"] == "/entrar"
    for ruta, params in (
        ("/cargas", {"ajeno": "VALOR-SECRETO-1"}),
        ("/cargas", {"formato": "csv"}),
        ("/cargas", {"con_rechazos": "VALOR-SECRETO-2"}),
        ("/cargas", {"formato_archivo": "VALOR-SECRETO-3"}),
        ("/cargas", {"desde": "VALOR-SECRETO-4"}),
        (f"/cargas/{CARGA_1}", {"ajeno": "VALOR-SECRETO-5"}),
        (f"/cargas/{CARGA_1}", {"motivo": "VALOR-SECRETO-6"}),
    ):
        r = memoria.get(ruta, params=params)
        assert r.status_code == 400 and r.headers["content-type"].startswith("text/html")
        assert "VALOR-SECRETO" not in r.text


def test_detalle_de_la_carga_de_la_demo_muestra_conteos_rechazos_y_evaluaciones(memoria):
    r = memoria.get(f"/cargas/{CARGA_1}")
    assert r.status_code == 200
    texto = html.unescape(r.text)
    for esperado in ("t38-uno.jsonl", "Rechazos por motivo", "Evaluaciones de esta carga"):
        assert esperado in texto
    assert f"/evaluaciones/{UUID(int=0x5000 + 3)}" in texto  # B1, que produjo esta carga
    assert "exchangeRate" in texto and textos.que_significa("PRECIO INVÁLIDO") in texto
    sin = html.unescape(memoria.get(f"/cargas/{CARGA_2}").text)
    assert "Sin renglones rechazados" in sin and "Exportar rechazos" not in sin


def test_id_de_carga_mal_formado_o_inexistente_da_404_html_sin_eco(memoria):
    for malo in ("no-es-un-uuid-ZZZ", str(UUID(int=0xDEAD))):
        r = memoria.get(f"/cargas/{malo}")
        assert r.status_code == 404 and r.headers["content-type"].startswith("text/html")
        assert malo not in r.text and "No encontrado" in r.text


# Una carga con cuatro rechazos que pasa por el cargador real, como la demo del Inc. 1. Cada
# renglón malo lleva un marcador que ninguna pantalla ni descarga debe repetir (DEC-181, DEC-250).
MARCADORES = tuple(f"PRIVADO-T44-{n}" for n in range(1, 5))
MOTIVOS = (
    "PRECIO INVÁLIDO",
    "DOMINIO NO AUTORIZADO",
    "CAMPO OBLIGATORIO FALTANTE (exchangeRate)",
    "TIPO DE REGISTRO DESCONOCIDO",
)


@pytest.fixture
def cuatro_rechazos(tmp_path, credenciales):
    c = Carga()
    oferta = _oferta_b1()
    url = oferta["productUrl"]
    malos = [
        _obs(
            oferta["retailerCode"],
            url,
            "29.00",
            oferta["extractedAt"],
            {**SIERRA, "title": f"Sierra {MARCADORES[0]}"},
            GTIN_SIERRA,
            price={"current": "0.00", "currency": "USD"},
        ),
        {**oferta, "productUrl": "https://ejemplo-no-autorizado.example.net/p/1"}
        | {"title": f"Sierra {MARCADORES[1]}"},
        {
            "recordType": "local_comparable",
            "brand": f"MARCA-{MARCADORES[2]}",
            "model": "DCF840",
            "condition": "used",
            "askingPrice": "2400.00",
            "currency": "MXN",
            "city": "san_diego",
            "date": "2026-10-05",
            "sold": False,
        },
        {"recordType": "coupon", "note": MARCADORES[3]},
    ]
    reporte = c.cargar("t44-demo.jsonl", *_historial_b1(), oferta, *malos, en=T0)
    assert reporte.rechazados == 4 and set(reporte.rechazados_por_motivo) == set(MOTIVOS)
    consultas = ConsultasLecturaMemoria(c.repo, CONFIG, ZONA)
    app = _app(consultas, tmp_path, credenciales)
    cliente = TestClient(
        app, headers={"Authorization": f"Bearer {credenciales[1]}"}, follow_redirects=False
    )
    return cliente, reporte


def _rechazos_en_pantalla(texto: str) -> int:
    tabla = texto.split('id="tabla-rechazos"')[1].split("</table>")[0]
    return tabla.count('data-encabezado="Renglón"')


def test_carga_con_cuatro_rechazos_muestra_uno_por_motivo_el_campo_y_las_evaluaciones(
    cuatro_rechazos,
):
    cliente, reporte = cuatro_rechazos
    r = cliente.get(f"/cargas/{reporte.id_carga}")
    assert r.status_code == 200
    texto = html.unescape(r.text)
    assert _rechazos_en_pantalla(texto) == 4
    for motivo in MOTIVOS:
        assert textos.que_significa(motivo) in texto
        assert textos.etiqueta(motivo) in texto
    assert "exchangeRate" in texto
    assert reporte.evaluaciones
    for id_ in reporte.evaluaciones:
        assert f"/evaluaciones/{id_}" in texto
    # Cada motivo es una pestaña con su cuenta, y "Todos" quita el filtro.
    pestanas = re.findall(
        r'<a href="([^"]+)"[^>]*>([^<]+)<span class="cuenta">(\d+)</span></a>', texto
    )
    assert pestanas[0] == (f"/cargas/{reporte.id_carga}", "Todos", "4")
    assert len(pestanas) == 5 and all("?motivo=" in p[0] and p[2] == "1" for p in pestanas[1:])
    assert f"/api/v1/cargas/{reporte.id_carga}/rechazos?formato=csv" in texto


def test_motivo_en_el_detalle_deja_solo_ese_rechazo_y_exporta_con_el_mismo_motivo(
    cuatro_rechazos,
):
    cliente, reporte = cuatro_rechazos
    ruta = f"/cargas/{reporte.id_carga}"
    base = cliente.get(ruta, params={"motivo": "PRECIO INVÁLIDO"}).text
    assert _rechazos_en_pantalla(base) == 1 and 'aria-current="page">Precio inválido' in base
    href, nombre = exportar(base)
    assert nombre == "Exportar rechazos (CSV)"
    destino = urlsplit(href)
    assert destino.path == f"/api/v1/cargas/{reporte.id_carga}/rechazos"
    assert parse_qs(destino.query) == {"formato": ["csv"], "motivo": ["PRECIO INVÁLIDO"]}
    # El código base da todos los rechazos de ese motivo; el completo, solo el de ese campo.
    solo_campo = cliente.get(ruta, params={"motivo": MOTIVOS[2]}).text
    assert _rechazos_en_pantalla(solo_campo) == 1
    base_campo = cliente.get(ruta, params={"motivo": "CAMPO OBLIGATORIO FALTANTE"}).text
    assert _rechazos_en_pantalla(base_campo) == 1
    fuera = cliente.get(ruta, params={"motivo": "VALOR-SECRETO-7"})
    assert fuera.status_code == 400 and "VALOR-SECRETO" not in fuera.text


def test_ninguna_respuesta_repite_el_contenido_de_un_renglon_rechazado(cuatro_rechazos):
    cliente, reporte = cuatro_rechazos
    id_ = reporte.id_carga
    respuestas = [
        cliente.get("/cargas"),
        cliente.get("/cargas", headers=HTMX),
        cliente.get(f"/cargas/{id_}"),
        cliente.get(f"/cargas/{id_}", headers=HTMX),
        cliente.get(f"/cargas/{id_}", params={"motivo": MOTIVOS[0]}),
        cliente.get(f"/cargas/{id_}", params={"motivo": MOTIVOS[2]}),
        cliente.get(f"/api/v1/cargas/{id_}"),
        cliente.get(f"/api/v1/cargas/{id_}/rechazos"),
        cliente.get(f"/api/v1/cargas/{id_}/rechazos", params={"formato": "csv"}),
        cliente.get("/api/v1/cargas", params={"formato": "csv"}),
        cliente.get("/api/v1/cargas"),
    ]
    for r in respuestas:
        assert r.status_code == 200
        cuerpo = html.unescape(r.content.decode("utf-8-sig"))
        assert not any(m in cuerpo for m in MARCADORES), r.url
    csv_rechazos = respuestas[-3].content.decode("utf-8-sig")
    assert len(list(csv.reader(io.StringIO(csv_rechazos)))) == 5  # encabezado y 4 rechazos
