"""Escenario C12 del tablero a nivel de API y CSV (T42; spec ``tablero``, ``api-y-acceso``).

Con los datos de ``lectura_datos`` y un instante ``al`` fijo: Oportunidades da B1 y luego B2, la
revisión manual da B5 con su nivel calculado, Solo referencia da B7 y el CSV con el mismo filtro
y el mismo ``al`` trae las mismas filas, en el mismo orden, con los encabezados de CTR-10. Se
corre con ``memoria`` y, bajo ``integracion``, con PostgreSQL (``OIP_TEST_DATABASE_URL``).
"""

import csv
import io
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from lectura_datos import AL, B1, B2, B5, B7
from oip.lectura.columnas import COLUMNAS_EVALUACIONES, COLUMNAS_REVISION, encabezados_csv
from oip.web.acceso import generar_token, linea_usuario
from oip.web.vistas.oportunidades import COLUMNAS_PANTALLA
from test_lectura_contrato import _lectura_de
from test_t42_api import CLAVE, app_de_prueba

AL_PARAMS = {"al": AL.isoformat()}


@pytest.fixture(scope="module")
def credenciales():
    token, linea_token = generar_token("lector")
    return linea_usuario("ana", CLAVE), token, linea_token


@pytest.fixture(params=["memoria", pytest.param("postgres", marks=pytest.mark.integracion)])
def api(request, tmp_path, credenciales):
    for lectura in _lectura_de(request.param):
        app = app_de_prueba(lectura.consultas, tmp_path, credenciales)
        cliente = TestClient(app, headers={"Authorization": f"Bearer {credenciales[1]}"})
        yield cliente


def _ids(api, ruta, **params):
    r = api.get(ruta, params={**AL_PARAMS, **params})
    assert r.status_code == 200
    return [f["id"] for f in r.json()["filas"]]


def _csv(api, ruta, **params):
    r = api.get(ruta, params={**AL_PARAMS, **params, "formato": "csv"})
    assert r.status_code == 200
    assert r.headers["content-type"] == "text/csv; charset=utf-8"
    return list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"), newline="")))


@pytest.mark.scenario("C12")
def test_oportunidades_da_b1_y_luego_b2(api):
    assert _ids(api, "/api/v1/evaluaciones", resultado="NIVEL_ASIGNADO") == [str(B1), str(B2)]


@pytest.mark.scenario("C12")
def test_la_revision_manual_da_b5_con_su_nivel_calculado(api):
    r = api.get("/api/v1/revision-manual", params=AL_PARAMS)
    (fila,) = r.json()["filas"]
    assert fila["id"] == str(B5)
    assert fila["nivel_calculado"]["codigo"] == "MUY_RECOMENDABLE"
    assert fila["amazon"]["nivel"] is None  # el nivel calculado no es un aviso


@pytest.mark.scenario("C12")
def test_solo_referencia_da_b7(api):
    assert _ids(api, "/api/v1/evaluaciones", resultado="SOLO_REFERENCIA") == [str(B7)]


@pytest.mark.scenario("C12")
def test_el_csv_trae_las_mismas_filas_en_el_mismo_orden_con_los_encabezados_de_ctr_10(api):
    filtro = {"resultado": "NIVEL_ASIGNADO", "orden": "nivel,-rendimiento"}
    encabezados, *filas = _csv(api, "/api/v1/evaluaciones", **filtro)
    assert encabezados == encabezados_csv(COLUMNAS_EVALUACIONES)
    assert len(filas) == 2
    json_filas = api.get("/api/v1/evaluaciones", params={**AL_PARAMS, **filtro}).json()["filas"]
    producto = encabezados.index("Producto")
    assert [f[producto] for f in filas] == [f["producto"] for f in json_filas]
    ganancia = encabezados.index("Amazon ganancia total")
    assert filas[0][ganancia] == "134.19"  # B1, con su valor guardado
    assert filas[1][encabezados.index("Nivel")] == "Vigilar"  # B2


@pytest.mark.scenario("C12")
def test_el_csv_de_revision_manual_y_de_solo_referencia(api):
    encabezados, *filas = _csv(api, "/api/v1/revision-manual")
    assert encabezados == encabezados_csv(COLUMNAS_REVISION) and len(filas) == 1
    assert filas[0][encabezados.index("Nivel calculado")] == "Muy recomendable"
    encabezados, *filas = _csv(api, "/api/v1/evaluaciones", resultado="SOLO_REFERENCIA")
    assert encabezados == encabezados_csv(COLUMNAS_EVALUACIONES) and len(filas) == 1


# --- La pantalla (T43) -----------------------------------------------------------------------


class _LectorDeTabla(HTMLParser):
    """Los enlaces ``/evaluaciones/<id>`` en orden y los encabezados de la primera tabla."""

    def __init__(self):
        super().__init__()
        self.enlaces: list[str] = []
        self.encabezados: list[tuple[str, list[str]]] = []
        self._tablas = 0
        self._en_th = False
        self._en_sub = False

    def handle_starttag(self, etiqueta, atributos):
        atributos = dict(atributos)
        if etiqueta == "table":
            self._tablas += 1
        elif etiqueta == "a" and atributos.get("href", "").startswith("/evaluaciones/"):
            self.enlaces.append(atributos["href"].removeprefix("/evaluaciones/"))
        elif etiqueta == "th" and self._tablas == 1:
            self._en_th = True
            self.encabezados.append(("", []))
        elif etiqueta == "span" and self._en_th and atributos.get("class") == "sub":
            self._en_sub = True
            self.encabezados[-1][1].append("")

    def handle_endtag(self, etiqueta):
        if etiqueta == "th":
            self._en_th = False
        elif etiqueta == "span":
            self._en_sub = False

    def handle_data(self, datos):
        if not self._en_th:
            return
        principal, subs = self.encabezados[-1]
        if self._en_sub:
            subs[-1] += datos
        else:
            self.encabezados[-1] = (principal + datos, subs)

    def planos(self) -> list[str]:
        """Hoja suelta: su texto; grupo: ``<grupo> <sub>`` por cada subcolumna."""
        resultado = []
        for principal, subs in self.encabezados:
            principal = principal.strip()
            resultado += [f"{principal} {s.strip()}" for s in subs] if subs else [principal]
        return resultado


def _pantalla(api, **params):
    r = api.get("/oportunidades", params={**AL_PARAMS, **params})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    lector = _LectorDeTabla()
    lector.feed(r.text)
    return lector


@pytest.mark.scenario("C12")
def test_la_pantalla_oportunidades_muestra_b1_antes_que_b2(api):
    assert _pantalla(api, resultado="NIVEL_ASIGNADO").enlaces[:2] == [str(B1), str(B2)]


@pytest.mark.scenario("C12")
def test_la_pantalla_solo_referencia_muestra_b7(api):
    assert _pantalla(api, resultado="SOLO_REFERENCIA").enlaces == [str(B7)]


@pytest.mark.scenario("C12")
def test_la_pantalla_trae_las_columnas_de_la_maqueta_y_el_csv_las_de_ctr_10(api):
    # DEC-356: la pantalla muestra las columnas de la maqueta aprobada (más viaje y aviso); el
    # CSV conserva todas las de CTR-10, con las mismas filas en el mismo orden.
    filtro = {"resultado": "NIVEL_ASIGNADO"}
    pantalla = _pantalla(api, **filtro)
    assert pantalla.planos() == [e for _, e, _ in COLUMNAS_PANTALLA]
    assert _csv(api, "/api/v1/evaluaciones", **filtro)[0] == encabezados_csv(COLUMNAS_EVALUACIONES)
    json_filas = api.get("/api/v1/evaluaciones", params={**AL_PARAMS, **filtro}).json()["filas"]
    ids = [f["id"] for f in json_filas]
    assert pantalla.enlaces[: len(ids)] == ids == [str(B1), str(B2)]
