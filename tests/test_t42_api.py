"""Pruebas de T42 de req-2026-0001-c-tablero: la API de solo lectura (CMP-31; CTR-08, CTR-14).

Datos sintéticos de ``lectura_datos`` sobre el adaptador en memoria; los tokens se generan aquí
sobre ``tmp_path``. Nada consulta comercios y ningún secreto sale en una aserción.
"""

import datetime as dt
import io
import json
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from lectura_datos import AL, B1, B1_REEVALUADA, B2, B2_PREVIA, B5, B7, CARGA_1, CARGA_2
from oip.cli import main
from oip.persistencia.lectura.postgres import ConsultasLecturaPostgres
from oip.web.acceso import Acceso, generar_token, linea_usuario
from oip.web.ajustes import AjustesWeb
from oip.web.app import crear_app
from test_lectura_contrato import DESPUES, _lectura_de

CLAVE = "clave-sintetica-9f3"
CONFIG = Path(__file__).resolve().parent.parent / "config" / "oip-config.yaml"
ENTORNO = {
    "OIP_WEB_HOST": "0.0.0.0",  # noqa: S104
    "OIP_WEB_PUERTO": "8000",
    "OIP_LECTURA_DATABASE_URL": "postgresql+psycopg://lector@db/oip_demo",
    "OIP_CONFIG": str(CONFIG),
    "OIP_WEB_LIMITE": "50",
    "OIP_WEB_LIMITE_MAX": "200",
    "OIP_WEB_CSV_MAX_FILAS": "10000",
    "OIP_WEB_SESION_HORAS": "12",
    "OIP_WEB_INTENTOS": "3",
    "OIP_WEB_VENTANA_INTENTOS_MIN": "15",
    "OIP_WEB_AVISO": "ninguno",
}
VALOR_SECRETO = "valor-secreto-sintetico-731"
AL_TEXTO = AL.isoformat()


@pytest.fixture(scope="module")
def credenciales():
    """Hashes generados una vez por módulo (scrypt es lento a propósito)."""
    token, linea_token = generar_token("lector")
    return linea_usuario("ana", CLAVE), token, linea_token


def secretos_en(directorio, credenciales):
    (directorio / "oip_web_usuarios").write_text(credenciales[0] + "\n", "utf-8")
    (directorio / "oip_api_tokens").write_text(credenciales[2] + "\n", "utf-8")


def app_de_prueba(consultas, directorio, credenciales, **ajustes):
    """``crear_app`` con las consultas dadas, un reloj fijo en ``AL`` y los secretos generados."""
    secretos_en(directorio, credenciales)
    entorno = {**ENTORNO, **ajustes}
    config = AjustesWeb.desde_entorno(entorno)
    reloj = lambda: AL  # noqa: E731
    acceso = Acceso.desde_archivos(directorio, config, reloj)
    return crear_app(consultas, config, acceso, reloj)


@pytest.fixture(scope="module")
def lectura():
    generador = _lectura_de("memoria")
    yield next(generador)
    generador.close()


@pytest.fixture
def cabecera(credenciales):
    return {"Authorization": f"Bearer {credenciales[1]}"}


@pytest.fixture
def cliente(lectura, tmp_path, credenciales):
    return TestClient(app_de_prueba(lectura.consultas, tmp_path, credenciales))


def cliente_con(lectura, tmp_path, credenciales, **ajustes):
    return TestClient(app_de_prueba(lectura.consultas, tmp_path, credenciales, **ajustes))


def sin_decimal_numerico(texto: str):
    """Carga el JSON y falla si algún número tiene parte decimal (un ``Decimal`` suelto)."""

    def falla(valor):
        pytest.fail(f"un número decimal en el JSON: {valor}")

    return json.loads(texto, parse_float=falla)


# --- Cada ruta con token ---------------------------------------------------------------------

AL_PARAMS = {"al": AL_TEXTO}


def _rutas(lectura):
    config = lectura.datos.id_config
    return [
        ("/api/v1/resumen", AL_PARAMS),
        ("/api/v1/evaluaciones", AL_PARAMS),
        (f"/api/v1/evaluaciones/{B1}", {}),
        (f"/api/v1/evaluaciones/{B1}/entrada", {}),
        (f"/api/v1/evaluaciones/{B1}/cadena", AL_PARAMS),
        ("/api/v1/revision-manual", AL_PARAMS),
        ("/api/v1/cargas", AL_PARAMS),
        (f"/api/v1/cargas/{CARGA_1}", {}),
        (f"/api/v1/cargas/{CARGA_1}/rechazos", {}),
        (f"/api/v1/configuraciones/{config}", {}),
        ("/api/v1/catalogos", {}),
    ]


def test_cada_ruta_da_200_con_token_y_nunca_un_decimal_numerico(lectura, cliente, cabecera):
    rutas = _rutas(lectura)
    assert len(rutas) == 11
    for ruta, params in rutas:
        respuesta = cliente.get(ruta, params=params, headers=cabecera)
        assert respuesta.status_code == 200, ruta
        assert respuesta.headers["content-type"].startswith("application/"), ruta
        sin_decimal_numerico(respuesta.text)


def test_las_cabeceras_de_seguridad_y_no_store_en_json_y_csv(cliente, cabecera):
    for params in ({}, {"formato": "csv"}):
        r = cliente.get("/api/v1/evaluaciones", params={**AL_PARAMS, **params}, headers=cabecera)
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["x-content-type-options"] == "nosniff"
        assert "content-security-policy" in r.headers
        assert r.headers["x-frame-options"] == "DENY"


def test_sin_token_da_401_con_www_authenticate(cliente, lectura):
    for ruta, params in _rutas(lectura):
        r = cliente.get(ruta, params=params)
        assert r.status_code == 401, ruta
        assert r.headers["www-authenticate"] == "Bearer"
        assert r.headers["content-type"] == "application/problem+json"


@pytest.mark.parametrize("metodo", ["POST", "PUT", "DELETE", "PATCH"])
def test_otros_metodos_dan_405_con_allow(cliente, cabecera, metodo):
    for ruta in ("/api/v1/resumen", "/api/v1/evaluaciones", f"/api/v1/cargas/{CARGA_1}"):
        r = cliente.request(metodo, ruta, headers=cabecera)
        assert r.status_code == 405, ruta
        assert "GET" in r.headers["allow"]
        assert r.headers["content-type"] == "application/problem+json"


# --- Json (CTR-08) ---------------------------------------------------------------------------


def test_evaluaciones_envuelve_montos_codigos_y_momentos(cliente, cabecera):
    r = cliente.get(
        "/api/v1/evaluaciones",
        params={**AL_PARAMS, "resultado": "NIVEL_ASIGNADO", "orden": "nivel,-rendimiento"},
        headers=cabecera,
    )
    cuerpo = r.json()
    assert [f["id"] for f in cuerpo["filas"]] == [str(B1), str(B2)]
    assert cuerpo["siguiente"] is None and set(cuerpo["al"]) == {"utc", "texto", "relativo"}
    assert cuerpo["al"]["utc"] == "2026-11-18T17:00:00Z"
    b1 = cuerpo["filas"][0]
    assert b1["precio"] == {"valor": "29.00", "texto": "$29.00"}
    assert b1["nivel"] == {"codigo": "MUY_RECOMENDABLE", "texto": "Muy recomendable"}
    assert b1["amazon"]["ganancia_total"] == {"valor": "134.19", "texto": "$134.19"}
    assert b1["descuento_real"]["texto"] == "75.6 %" and b1["descuento_real"]["valor"] != "75.6"
    assert b1["evaluada"]["utc"].endswith("Z") and b1["ya_no_recomendada"] is False
    assert b1["sucursal"] == "tp-02"


def test_el_detalle_trae_versiones_rn_como_objeto(cliente, cabecera):
    d = cliente.get(f"/api/v1/evaluaciones/{B1}", headers=cabecera).json()
    assert d["versiones_rn"]["RN-001"] == 2 and d["id"] == str(B1)
    assert d["id_anterior"] is None and d["configuracion"]["id"] > 0
    assert d["referencias"]["precio_habitual"]["texto"] == "$119.00"


def test_el_detalle_de_carga_lista_rechazados_por_motivo(cliente, cabecera):
    d = cliente.get(f"/api/v1/cargas/{CARGA_1}", headers=cabecera).json()
    por_motivo = {x["motivo"]["codigo"]: x["cantidad"] for x in d["rechazados_por_motivo"]}
    assert por_motivo == {"PRECIO INVÁLIDO": 1, "CAMPO OBLIGATORIO FALTANTE (exchangeRate)": 1}


def test_el_resumen_lleva_su_instante(cliente, cabecera):
    r = cliente.get("/api/v1/resumen", params=AL_PARAMS, headers=cabecera).json()
    assert r["al"] == "2026-11-18T17:00:00Z" and r["cargados"] > 0
    # Sin ``al`` toma el reloj inyectado.
    assert cliente.get("/api/v1/resumen", headers=cabecera).json()["al"] == r["al"]


def test_vista_y_filtros_de_la_api(cliente, cabecera):
    def ids(**params):
        r = cliente.get("/api/v1/evaluaciones", params={**AL_PARAMS, **params}, headers=cabecera)
        assert r.status_code == 200
        return [f["id"] for f in r.json()["filas"]]

    assert set(ids()) == {str(x) for x in (B1, B2, B5, B7)}  # sin ``resultado``: no filtra
    assert ids(resultado="SOLO_REFERENCIA") == [str(B7)]
    assert ids(vista="historial", ya_no_recomendada="false")
    assert ids(comercio="homedepot") is not None
    assert ids(nivel=["MUY_RECOMENDABLE", "VIGILAR"], resultado="NIVEL_ASIGNADO") == [
        str(B1),
        str(B2),
    ]


def test_la_pagina_siguiente_continua(cliente, cabecera):
    params = {**AL_PARAMS, "resultado": "NIVEL_ASIGNADO", "limite": "1"}
    uno = cliente.get("/api/v1/evaluaciones", params=params, headers=cabecera).json()
    assert [f["id"] for f in uno["filas"]] == [str(B1)] and uno["siguiente"]
    dos = cliente.get(
        "/api/v1/evaluaciones", params={**params, "despues_de": uno["siguiente"]}, headers=cabecera
    ).json()
    assert [f["id"] for f in dos["filas"]] == [str(B2)] and dos["siguiente"] is None


def test_la_revision_manual_da_b5(cliente, cabecera):
    r = cliente.get("/api/v1/revision-manual", params=AL_PARAMS, headers=cabecera).json()
    assert [f["id"] for f in r["filas"]] == [str(B5)]
    assert r["filas"][0]["nivel_calculado"]["codigo"] == "MUY_RECOMENDABLE"


def test_las_cargas_y_sus_filtros(cliente, cabecera):
    def ids(**params):
        r = cliente.get("/api/v1/cargas", params={**AL_PARAMS, **params}, headers=cabecera)
        return [f["id"] for f in r.json()["filas"]]

    assert ids() == [str(CARGA_2), str(CARGA_1)]
    assert ids(con_rechazos="true") == [str(CARGA_1)]
    assert ids(formato_archivo="csv") == [str(CARGA_2)]


# --- Cadena, entrada, rechazos, catálogos ----------------------------------------------------


def test_la_cadena_va_de_la_mas_vieja_a_la_mas_nueva(cliente, cabecera):
    def cadena(id_, al):
        r = cliente.get(
            f"/api/v1/evaluaciones/{id_}/cadena", params={"al": al.isoformat()}, headers=cabecera
        )
        assert r.status_code == 200
        return r.json()

    despues = cadena(B1, DESPUES)
    assert [f["id"] for f in despues["filas"]] == [str(B1), str(B1_REEVALUADA)]
    assert set(despues["filas"][0]) == {
        "id",
        "resultado",
        "nivel",
        "evaluada",
        "ya_no_recomendada",
        "referencias_cambiadas",
    }
    assert despues["al"] == DESPUES.isoformat().replace("+00:00", "Z")
    # Desde cualquier punto de la cadena se llega a la misma.
    assert [f["id"] for f in cadena(B1_REEVALUADA, DESPUES)["filas"]] == [
        str(B1),
        str(B1_REEVALUADA),
    ]
    assert [f["id"] for f in cadena(B1, AL)["filas"]] == [str(B1)]
    assert [f["id"] for f in cadena(B2, AL)["filas"]] == [str(B2_PREVIA), str(B2)]
    r = cliente.get(
        f"/api/v1/evaluaciones/{B1_REEVALUADA}/cadena", params=AL_PARAMS, headers=cabecera
    )
    assert r.status_code == 404  # a ``al`` esa evaluación aún no existe


def test_la_entrada_se_descarga_tal_cual(lectura, cliente, cabecera):
    r = cliente.get(f"/api/v1/evaluaciones/{B1}/entrada", headers=cabecera)
    assert r.headers["content-disposition"] == f'attachment; filename="entrada-{B1}.json"'
    assert r.json() == json.loads(json.dumps(lectura.consultas.entrada(B1)))


def test_los_rechazos_se_filtran_por_motivo(cliente, cabecera):
    def renglones(**params):
        r = cliente.get(f"/api/v1/cargas/{CARGA_1}/rechazos", params=params, headers=cabecera)
        assert r.status_code == 200
        return [f["renglon"] for f in r.json()["filas"]]

    assert renglones() == [3, 5]
    assert renglones(motivo="PRECIO INVÁLIDO") == [3]
    assert renglones(motivo="CAMPO OBLIGATORIO FALTANTE") == [5]  # el código base da todos
    assert renglones(motivo="CAMPO OBLIGATORIO FALTANTE (exchangeRate)") == [5]
    assert renglones(motivo="CAMPO OBLIGATORIO FALTANTE (otro)") == []
    cuerpo = cliente.get(f"/api/v1/cargas/{CARGA_1}/rechazos", headers=cabecera).json()
    assert cuerpo["carga"] == {
        "archivo": "t38-uno.jsonl",
        "cargados": cuerpo["carga"]["cargados"],
        "rechazados": 2,
        "duplicados": 0,
    }


def test_los_catalogos_traen_codigos_y_etiquetas(cliente, cabecera):
    c = cliente.get("/api/v1/catalogos", headers=cabecera).json()
    assert set(c) == {
        "resultado",
        "nivel",
        "canal",
        "categoria",
        "calidad_precio",
        "confianza",
        "motivo",
        "motivo_rechazo",
        "comercios",
    }
    assert {"codigo": "NIVEL_ASIGNADO", "texto": "Oportunidad"} in c["resultado"]
    assert {"codigo": "homedepot", "texto": "Home Depot"} in c["comercios"]
    assert c["comercios"][-1]["codigo"] == "particular"


# --- Csv -------------------------------------------------------------------------------------


def test_el_csv_de_cada_lista_lleva_su_tipo_y_su_archivo(cliente, cabecera):
    esperado = {
        "/api/v1/evaluaciones": "evaluaciones-20261118T170000Z.csv",
        "/api/v1/revision-manual": "revision-manual-20261118T170000Z.csv",
        "/api/v1/cargas": "cargas-20261118T170000Z.csv",
    }
    for ruta, archivo in esperado.items():
        r = cliente.get(ruta, params={**AL_PARAMS, "formato": "csv"}, headers=cabecera)
        assert r.status_code == 200, ruta
        assert r.headers["content-type"] == "text/csv; charset=utf-8"
        assert r.headers["content-disposition"] == f'attachment; filename="{archivo}"'
        assert r.content.startswith("\ufeff".encode())
    r = cliente.get(
        f"/api/v1/cargas/{CARGA_1}/rechazos", params={"formato": "csv"}, headers=cabecera
    )
    assert r.headers["content-type"] == "text/csv; charset=utf-8"
    assert len(r.content.decode("utf-8-sig").splitlines()) == 3


def test_mas_filas_que_el_maximo_da_400_y_no_exporta_a_medias(
    lectura, tmp_path, credenciales, cabecera
):
    cliente = cliente_con(lectura, tmp_path, credenciales, OIP_WEB_CSV_MAX_FILAS="1")
    casos = [
        ("/api/v1/evaluaciones", {**AL_PARAMS, "vista": "historial"}),
        ("/api/v1/cargas", AL_PARAMS),
        (f"/api/v1/cargas/{CARGA_1}/rechazos", {}),
    ]
    for ruta, params in casos:
        r = cliente.get(ruta, params={**params, "formato": "csv"}, headers=cabecera)
        assert r.status_code == 400, ruta
        assert r.headers["content-type"] == "application/problem+json"
        assert "acota los filtros" in r.json()["detail"]
        assert "content-disposition" not in r.headers
    # Una fila no excede el máximo de 1.
    uno = cliente.get(
        "/api/v1/revision-manual", params={**AL_PARAMS, "formato": "csv"}, headers=cabecera
    )
    assert uno.status_code == 200


# --- Errores ---------------------------------------------------------------------------------


@pytest.mark.parametrize("malo", ["no-es-un-uuid", VALOR_SECRETO, str(B1)[:-1], "0" * 31])
def test_un_id_mal_formado_da_404_sin_eco(cliente, cabecera, malo):
    for ruta in ("evaluaciones/{}", "evaluaciones/{}/entrada", "evaluaciones/{}/cadena"):
        r = cliente.get("/api/v1/" + ruta.format(malo), headers=cabecera)
        assert r.status_code == 404, ruta
        assert malo not in r.text
    for ruta in ("cargas/{}", "cargas/{}/rechazos"):
        assert cliente.get("/api/v1/" + ruta.format(malo), headers=cabecera).status_code == 404


def test_un_id_inexistente_da_404(cliente, cabecera):
    inexistente = "00000000-0000-0000-0000-00000000dead"
    for ruta in (
        f"evaluaciones/{inexistente}",
        f"evaluaciones/{inexistente}/entrada",
        f"evaluaciones/{inexistente}/cadena",
        f"cargas/{inexistente}",
        f"cargas/{inexistente}/rechazos",
        "configuraciones/999999",
    ):
        r = cliente.get("/api/v1/" + ruta, headers=cabecera)
        assert r.status_code == 404, ruta
        assert r.headers["content-type"] == "application/problem+json"


@pytest.mark.parametrize("malo", ["abc", "-1", "1.5", VALOR_SECRETO, "9" * 30, "١٢"])
def test_un_id_de_configuracion_que_no_es_entero_da_404(cliente, cabecera, malo):
    r = cliente.get(f"/api/v1/configuraciones/{quote(malo)}", headers=cabecera)
    assert r.status_code == 404 and malo not in r.text


@pytest.mark.parametrize(
    ("ruta", "params", "nombre"),
    [
        ("/api/v1/evaluaciones", {"resultado": VALOR_SECRETO}, "resultado"),
        ("/api/v1/evaluaciones", {"nivel": VALOR_SECRETO}, "nivel"),
        ("/api/v1/evaluaciones", {"canal": VALOR_SECRETO}, "canal"),
        ("/api/v1/evaluaciones", {"comercio": VALOR_SECRETO}, "comercio"),
        ("/api/v1/evaluaciones", {"categoria": VALOR_SECRETO}, "categoria"),
        ("/api/v1/evaluaciones", {"calidad": VALOR_SECRETO}, "calidad"),
        ("/api/v1/evaluaciones", {"confianza": VALOR_SECRETO}, "confianza"),
        ("/api/v1/evaluaciones", {"motivo": VALOR_SECRETO}, "motivo"),
        ("/api/v1/evaluaciones", {"vista": VALOR_SECRETO}, "vista"),
        ("/api/v1/evaluaciones", {"ya_no_recomendada": VALOR_SECRETO}, "ya_no_recomendada"),
        ("/api/v1/evaluaciones", {"orden": VALOR_SECRETO}, "orden"),
        ("/api/v1/evaluaciones", {"orden": "nivel,nivel"}, "orden"),
        ("/api/v1/evaluaciones", {"limite": VALOR_SECRETO}, "limite"),
        ("/api/v1/evaluaciones", {"limite": "0"}, "limite"),
        ("/api/v1/evaluaciones", {"limite": "-3"}, "limite"),
        ("/api/v1/evaluaciones", {"formato": VALOR_SECRETO}, "formato"),
        ("/api/v1/evaluaciones", {"al": VALOR_SECRETO}, "al"),
        ("/api/v1/evaluaciones", {"al": "2026-11-18T17:00:00"}, "al"),
        ("/api/v1/evaluaciones", {"desde": VALOR_SECRETO}, "desde"),
        ("/api/v1/evaluaciones", {"hasta": "2026-11-18"}, "hasta"),
        ("/api/v1/revision-manual", {"canal_por_revisar": VALOR_SECRETO}, "canal_por_revisar"),
        ("/api/v1/revision-manual", {"orden": "rendimiento"}, "orden"),
        ("/api/v1/cargas", {"formato_archivo": VALOR_SECRETO}, "formato_archivo"),
        ("/api/v1/cargas", {"con_rechazos": "si"}, "con_rechazos"),
        (f"/api/v1/cargas/{CARGA_1}/rechazos", {"motivo": VALOR_SECRETO}, "motivo"),
        (
            f"/api/v1/cargas/{CARGA_1}/rechazos",
            {"motivo": "CAMPO OBLIGATORIO FALTANTE ("},
            "motivo",
        ),
        ("/api/v1/resumen", {"al": VALOR_SECRETO}, "al"),
    ],
)
def test_un_parametro_invalido_da_400_con_su_nombre_y_sin_el_valor(
    cliente, cabecera, ruta, params, nombre
):
    r = cliente.get(ruta, params=params, headers=cabecera)
    assert r.status_code == 400
    assert r.headers["content-type"] == "application/problem+json"
    cuerpo = r.json()
    assert cuerpo["status"] == 400 and f"«{nombre}»" in cuerpo["detail"]
    assert VALOR_SECRETO not in r.text


def test_un_parametro_repetido_donde_va_uno_da_400(cliente, cabecera):
    r = cliente.get("/api/v1/evaluaciones?limite=1&limite=2", headers=cabecera)
    assert r.status_code == 400


@pytest.mark.parametrize(
    "ruta",
    [
        "/api/v1/resumen?zzz=1",
        "/api/v1/resumen?formato=csv",
        "/api/v1/evaluaciones?zzz=1",
        "/api/v1/evaluaciones?resultados=NIVEL_ASIGNADO",
        f"/api/v1/evaluaciones/{B1}?al=2026-11-18T17:00:00Z",
        f"/api/v1/evaluaciones/{B1}/entrada?formato=csv",
        f"/api/v1/evaluaciones/{B1}/cadena?formato=csv",
        "/api/v1/revision-manual?resultado=NIVEL_ASIGNADO",
        "/api/v1/cargas?motivo=PRECIO%20INV%C3%81LIDO",
        f"/api/v1/cargas/{CARGA_1}?formato=csv",
        f"/api/v1/cargas/{CARGA_1}/rechazos?al=2026-11-18T17:00:00Z",
        "/api/v1/configuraciones/1?formato=csv",
        "/api/v1/catalogos?formato=csv",
    ],
)
def test_un_parametro_que_la_ruta_no_acepta_da_400_sin_nombrarlo(cliente, cabecera, ruta):
    r = cliente.get(ruta, headers=cabecera)
    assert r.status_code == 400
    assert r.json()["detail"] == "Hay un parámetro que esta ruta no acepta."
    assert r.headers["content-type"] == "application/problem+json"


def test_un_limite_mayor_al_maximo_da_400(cliente, cabecera):
    assert cliente.get("/api/v1/evaluaciones?limite=200", headers=cabecera).status_code == 200
    r = cliente.get("/api/v1/evaluaciones?limite=201", headers=cabecera)
    assert r.status_code == 400 and "201" not in r.text
    assert cliente.get("/api/v1/cargas?limite=201", headers=cabecera).status_code == 400


def test_un_cursor_alterado_da_400_sin_eco(cliente, cabecera):
    params = {**AL_PARAMS, "limite": "1"}
    siguiente = cliente.get("/api/v1/evaluaciones", params=params, headers=cabecera).json()[
        "siguiente"
    ]
    assert siguiente
    for cursor in (siguiente[:-3], "AAAA", VALOR_SECRETO, siguiente + "x"):
        r = cliente.get(
            "/api/v1/evaluaciones", params={**params, "despues_de": cursor}, headers=cabecera
        )
        assert r.status_code == 400, cursor
        assert cursor not in r.text and "«despues_de»" in r.json()["detail"]
    # El cursor de otro instante tampoco sirve.
    otro = {"al": (AL - dt.timedelta(hours=1)).isoformat(), "limite": "1", "despues_de": siguiente}
    assert cliente.get("/api/v1/evaluaciones", params=otro, headers=cabecera).status_code == 400


def test_la_barra_final_no_redirige_ni_con_host_ajeno(lectura, tmp_path, credenciales, cabecera):
    cliente = TestClient(
        app_de_prueba(lectura.consultas, tmp_path, credenciales), follow_redirects=False
    )
    for cabeceras in ({"Host": "malo.example"}, {"Host": "malo.example", **cabecera}):
        r = cliente.get("/api/v1/evaluaciones/", headers=cabeceras)
        assert r.status_code != 307
        assert not any("malo.example" in v for v in r.headers.values())
    assert cliente.get("/api/v1/evaluaciones/", headers={"Host": "malo.example"}).status_code in (
        401,
        404,
    )
    assert cliente.get("/api/v1/evaluaciones/", headers=cabecera).status_code == 404


# --- ``oip web`` conecta las consultas -------------------------------------------------------


def test_oip_web_pasa_a_crear_app_las_consultas_de_postgres(tmp_path, credenciales):
    secretos_en(tmp_path, credenciales)
    llamadas = []
    codigo = main(["web"], entorno=ENTORNO, servir=lambda *a: llamadas.append(a), secretos=tmp_path)
    assert codigo == 0
    ((app, _, _),) = llamadas
    assert isinstance(app.state.consultas, ConsultasLecturaPostgres)


def test_oip_web_sale_con_1_si_la_configuracion_no_existe(tmp_path, credenciales):
    secretos_en(tmp_path, credenciales)
    errores = io.StringIO()
    llamadas = []
    codigo = main(
        ["web"],
        entorno={**ENTORNO, "OIP_CONFIG": str(tmp_path / "no-existe.yaml")},
        errores=errores,
        servir=lambda *a: llamadas.append(a),
        secretos=tmp_path,
    )
    assert codigo == 1 and llamadas == []
    assert errores.getvalue().startswith("oip:")


def test_oip_web_sale_con_1_si_la_configuracion_es_invalida(tmp_path, credenciales):
    secretos_en(tmp_path, credenciales)
    mala = tmp_path / "mala.yaml"
    mala.write_text("contenido-sintetico-invalido: [", "utf-8")
    errores = io.StringIO()
    codigo = main(
        ["web"],
        entorno={**ENTORNO, "OIP_CONFIG": str(mala)},
        errores=errores,
        servir=lambda *a: pytest.fail("no debe servir"),
        secretos=tmp_path,
    )
    assert codigo == 1 and "contenido-sintetico" not in errores.getvalue()


def test_oip_web_sale_con_1_sin_la_url_si_el_secreto_de_lectura_esta_vacio(tmp_path, credenciales):
    secretos_en(tmp_path, credenciales)
    (tmp_path / "oip_lector_password").write_text("", "utf-8")
    errores = io.StringIO()
    codigo = main(
        ["web"],
        entorno=ENTORNO,
        errores=errores,
        servir=lambda *a: pytest.fail("no debe servir"),
        secretos=tmp_path,
    )
    assert codigo == 1 and "postgresql" not in errores.getvalue()
