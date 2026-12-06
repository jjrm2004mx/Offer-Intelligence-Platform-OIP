"""Pruebas de T47 (47.2) de req-2026-0001-c-tablero: las rutas ``/api/v1/articulos*`` (CTR-14).

Datos sintéticos de ``lectura_datos_articulos`` sobre el adaptador en memoria; reutiliza la
preparación de la app de ``test_t42_api``. Nada consulta comercios.
"""

import csv
import io
from urllib.parse import quote
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from lectura_datos import AL, B1, FUTURO, REFERENCIA, SIERRA, SIN_CODIGO, TALADRO
from lectura_datos_articulos import MINUSCULA, P_FICHA, P_SIERRA_2
from oip.lectura.columnas import COLUMNAS_ARTICULOS, encabezados_csv
from oip.web.acceso import generar_token, linea_usuario
from test_lectura_contrato import _articulos_de
from test_t42_api import (
    AL_PARAMS,
    VALOR_SECRETO,
    app_de_prueba,
    sin_decimal_numerico,
)

ORDEN_AL = [SIERRA, TALADRO, SIN_CODIGO, REFERENCIA, MINUSCULA]
RAIZ = "/api/v1/articulos"
TP02 = UUID(int=0x3901)


@pytest.fixture(scope="module")
def cred():
    token, linea_token = generar_token("lector")
    return linea_usuario("ana", "clave-sintetica-9f3"), token, linea_token


@pytest.fixture
def cab(cred):
    return {"Authorization": f"Bearer {cred[1]}"}


@pytest.fixture(scope="module")
def datos():
    generador = _articulos_de("memoria")
    yield next(generador)
    generador.close()


@pytest.fixture
def cliente(datos, tmp_path, cred):
    return TestClient(app_de_prueba(datos.consultas, tmp_path, cred))


def ids(respuesta):
    assert respuesta.status_code == 200, respuesta.text
    return [f["id"] for f in respuesta.json()["filas"]]


def get(cliente, cab, ruta, **params):
    return cliente.get(ruta, params={**AL_PARAMS, **params}, headers=cab)


def test_cada_ruta_da_200_y_nunca_un_decimal_numerico(cliente, cab):
    for ruta in (
        RAIZ,
        f"{RAIZ}/{SIERRA}",
        f"{RAIZ}/{SIERRA}/precios",
        f"{RAIZ}/{SIERRA}/disponibilidad",
        f"{RAIZ}/{SIERRA}/amazon",
        f"{RAIZ}/{SIERRA}/capturas",
    ):
        r = get(cliente, cab, ruta)
        assert r.status_code == 200, ruta
        assert r.headers["content-type"].startswith("application/json"), ruta
        sin_decimal_numerico(r.text)


def test_la_lista_va_en_el_orden_de_la_bateria_con_cifras_envueltas(cliente, cab):
    r = get(cliente, cab, RAIZ)
    assert ids(r) == [str(i) for i in ORDEN_AL]
    cuerpo = r.json()
    assert cuerpo["siguiente"] is None and set(cuerpo["al"]) == {"utc", "texto", "relativo"}
    sierra = cuerpo["filas"][0]
    assert sierra["nombre"] == "MarcaT T-38A" and sierra["comercios"] == 2
    assert sierra["precio_mas_bajo"] == {"valor": "27.00", "texto": "$27.00"}
    assert sierra["comercio_mas_bajo"]["codigo"] == "tienda-prueba-2"
    assert sierra["ultima_evaluacion"]["id"] == str(B1)
    assert sierra["identificadores"][0]["valor"] == "marcat|t-38a"


@pytest.mark.parametrize(
    ("params", "esperado"),
    [
        ({"q": "t-38a"}, [SIERRA]),
        ({"q": " MARCAT "}, [SIERRA, TALADRO, REFERENCIA]),
        ({"categoria": "electronics"}, [REFERENCIA]),
        ({"categoria": ["electronics", "tools"]}, ORDEN_AL),
        ({"comercio": "tienda-prueba-2"}, [SIERRA]),
        ({"con_oportunidad": "true"}, [SIERRA, TALADRO]),
        ({"con_oportunidad": "false"}, [SIN_CODIGO, REFERENCIA, MINUSCULA]),
        ({"en_revision": "true"}, [SIN_CODIGO]),
        ({"orden": "-nombre"}, [MINUSCULA, SIN_CODIGO, REFERENCIA, TALADRO, SIERRA]),
    ],
)
def test_los_filtros_de_la_lista(cliente, cab, params, esperado):
    assert ids(get(cliente, cab, RAIZ, **params)) == [str(i) for i in esperado]


def test_la_paginacion_con_despues_de(cliente, cab):
    p1 = get(cliente, cab, RAIZ, limite=2).json()
    p2 = get(cliente, cab, RAIZ, limite=2, despues_de=p1["siguiente"]).json()
    p3 = get(cliente, cab, RAIZ, limite=2, despues_de=p2["siguiente"]).json()
    todas = [f["id"] for p in (p1, p2, p3) for f in p["filas"]]
    assert todas == [str(i) for i in ORDEN_AL] and p3["siguiente"] is None


def test_el_detalle_de_sierra(cliente, cab):
    d = get(cliente, cab, f"{RAIZ}/{SIERRA}").json()
    assert d["nombre"] == "MarcaT T-38A" and d["identificacion"]["codigo"] == "confirmed"
    assert [p["id"] for p in d["publicaciones"]] == [str(TP02), str(P_FICHA), str(P_SIERRA_2)]
    assert d["publicaciones"][0]["precio"] == {"valor": "29.00", "texto": "$29.00"}
    assert d["publicaciones"][2]["disponibilidad"]["estado"]["codigo"] == "limited_stock"
    assert [e["id"] for e in d["evaluaciones"]] == [str(B1)]


def test_las_tres_series_y_las_capturas(cliente, cab):
    p = get(cliente, cab, f"{RAIZ}/{SIERRA}/precios").json()
    assert p["al"] == "2026-11-18T17:00:00Z"
    assert [s["id_publicacion"] for s in p["series"]] == [str(TP02), str(P_FICHA), str(P_SIERRA_2)]
    assert [x["precio"]["valor"] for x in p["series"][2]["puntos"]] == ["35.00", "27.00"]
    solo = get(cliente, cab, f"{RAIZ}/{SIERRA}/precios", comercio="tienda-prueba-2").json()
    assert [s["id_publicacion"] for s in solo["series"]] == [str(P_SIERRA_2)]
    d = get(cliente, cab, f"{RAIZ}/{SIERRA}/disponibilidad").json()
    assert [x["estado"]["codigo"] for x in d["series"][2]["puntos"]] == [
        "out_of_stock",
        "limited_stock",
    ]
    a = get(cliente, cab, f"{RAIZ}/{SIERRA}/amazon").json()
    assert [x["precio_buy_box"]["valor"] for x in a["puntos"]] == ["119.00", "115.00"]
    c = get(cliente, cab, f"{RAIZ}/{SIERRA}/capturas").json()
    assert len(c["comparables"]) == 1 and c["demanda_local"]["nivel"]["codigo"] == "medium"
    assert c["comparables"][0]["tipo_de_cambio"] == "17.3"
    assert "load_run_id" not in c["comparables"][0] and "gtin" not in c["comparables"][0]


def test_el_csv_trae_bom_encabezados_y_las_mismas_filas_que_el_json(cliente, cab):
    r = get(cliente, cab, RAIZ, formato="csv")
    assert r.status_code == 200 and r.headers["content-type"] == "text/csv; charset=utf-8"
    assert r.content.startswith("\ufeff".encode())
    filas = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert filas[0] == encabezados_csv(COLUMNAS_ARTICULOS)
    assert filas[0][0] == "Artículo" and filas[0][-1] == "Visto"
    nombres = [f["nombre"] for f in get(cliente, cab, RAIZ).json()["filas"]]
    assert [f[0] for f in filas[1:]] == nombres
    sierra = dict(zip(filas[0], filas[1], strict=True))
    assert sierra["Precio más bajo"] == "27.00" and sierra["Comercios"] == "2"
    assert sierra["Identificadores"] == "marcat|t-38a"
    assert sierra["Nivel"] == "Muy recomendable"


def test_mas_filas_que_el_maximo_da_400(datos, tmp_path, cred):
    cliente = TestClient(app_de_prueba(datos.consultas, tmp_path, cred, OIP_WEB_CSV_MAX_FILAS="4"))
    r = cliente.get(RAIZ, params={**AL_PARAMS, "formato": "csv"}, headers=_cab(cred))
    assert r.status_code == 400 and "acota los filtros" in r.json()["detail"]
    assert "content-disposition" not in r.headers


def _cab(cred):
    return {"Authorization": f"Bearer {cred[1]}"}


@pytest.mark.parametrize("malo", ["no-es-un-uuid", VALOR_SECRETO, str(SIERRA)[:-1]])
def test_un_id_mal_formado_o_inexistente_da_404_sin_eco(cliente, cab, malo):
    for sufijo in ("", "/precios", "/disponibilidad", "/amazon", "/capturas"):
        r = get(cliente, cab, f"{RAIZ}/{quote(malo)}{sufijo}")
        assert r.status_code == 404 and malo not in r.text, sufijo
    r = get(cliente, cab, f"{RAIZ}/{UUID(int=0x47FF)}")
    assert r.status_code == 404


def test_un_articulo_no_visible_a_al_da_404(cliente, cab):
    for sufijo in ("", "/precios", "/disponibilidad", "/amazon", "/capturas"):
        assert get(cliente, cab, f"{RAIZ}/{FUTURO}{sufijo}").status_code == 404, sufijo


@pytest.mark.parametrize(
    ("ruta", "params", "nombre"),
    [
        (RAIZ, {"q": "x" * 101}, "q"),
        (RAIZ, {"categoria": VALOR_SECRETO}, "categoria"),
        (RAIZ, {"comercio": VALOR_SECRETO}, "comercio"),
        (RAIZ, {"orden": "nivel"}, "orden"),
        (RAIZ, {"con_oportunidad": VALOR_SECRETO}, "con_oportunidad"),
        (
            f"{RAIZ}/{SIERRA}/precios",
            {"desde": AL.isoformat(), "hasta": "2026-11-18T16:00:00Z"},
            "hasta",
        ),
        (f"{RAIZ}/{SIERRA}/precios", {"comercio": VALOR_SECRETO}, "comercio"),
        (f"{RAIZ}/{SIERRA}/disponibilidad", {"comercio": VALOR_SECRETO}, "comercio"),
        (f"{RAIZ}/{SIERRA}/amazon", {"desde": VALOR_SECRETO}, "desde"),
    ],
)
def test_un_valor_invalido_da_400_sin_eco(cliente, cab, ruta, params, nombre):
    r = get(cliente, cab, ruta, **params)
    assert r.status_code == 400
    assert r.headers["content-type"] == "application/problem+json"
    assert f"«{nombre}»" in r.json()["detail"]
    assert VALOR_SECRETO not in r.text and "xxx" not in r.text


@pytest.mark.parametrize(
    "ruta",
    [
        f"{RAIZ}?zzz=1",
        f"{RAIZ}/{SIERRA}?desde=2026-11-18T10:00:00Z",
        f"{RAIZ}/{SIERRA}/precios?formato=csv",
        f"{RAIZ}/{SIERRA}/amazon?comercio=tienda-prueba",
        f"{RAIZ}/{SIERRA}/capturas?limite=1",
    ],
)
def test_un_parametro_ajeno_da_400(cliente, cab, ruta):
    assert cliente.get(ruta, headers=cab).status_code == 400


@pytest.mark.parametrize("metodo", ["POST", "PUT", "DELETE", "PATCH"])
def test_otros_metodos_dan_405(cliente, cab, metodo):
    for ruta in (RAIZ, f"{RAIZ}/{SIERRA}", f"{RAIZ}/{SIERRA}/capturas"):
        r = cliente.request(metodo, ruta, headers=cab)
        assert r.status_code == 405 and "GET" in r.headers["allow"], ruta


def test_sin_token_da_401_con_www_authenticate(cliente):
    for ruta in (RAIZ, f"{RAIZ}/{SIERRA}", f"{RAIZ}/{SIERRA}/precios", f"{RAIZ}/{SIERRA}/amazon"):
        r = cliente.get(ruta, params=AL_PARAMS)
        assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer", ruta
