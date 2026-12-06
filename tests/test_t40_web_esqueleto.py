"""Pruebas de T40 de req-2026-0001-c-tablero: esqueleto del servicio web (sin escenarios).

Datos sintéticos; nada consulta comercios.
"""

import dataclasses
import datetime as dt
import io
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from oip.cli import main
from oip.web.acceso import generar_token, linea_usuario
from oip.web.ajustes import AjustesWeb, ErrorAjustes
from oip.web.app import crear_app

RAIZ_REPO = Path(__file__).resolve().parents[1]

ENTORNO = {
    "OIP_WEB_HOST": "0.0.0.0",  # noqa: S104
    "OIP_WEB_PUERTO": "8000",
    "OIP_LECTURA_DATABASE_URL": "postgresql+psycopg://lector@db/oip_demo",
    "OIP_CONFIG": "config/oip-config.yaml",
    "OIP_WEB_LIMITE": "50",
    "OIP_WEB_LIMITE_MAX": "200",
    "OIP_WEB_CSV_MAX_FILAS": "10000",
    "OIP_WEB_SESION_HORAS": "12",
    "OIP_WEB_INTENTOS": "5",
    "OIP_WEB_VENTANA_INTENTOS_MIN": "15",
    "OIP_WEB_AVISO": "ninguno",
}


@dataclasses.dataclass
class AccesoQueNiegaTodo:
    """Doble de prueba: niega todo."""

    def permite(self, solicitud: object) -> bool:
        return False


@dataclasses.dataclass
class AccesoQueLoPermiteTodo:
    """Doble de prueba para las rutas de T40, que no prueban el acceso (T41 lo prueba)."""

    def permite(self, solicitud: object) -> bool:
        return True


def _reloj() -> dt.datetime:
    return dt.datetime(2026, 12, 6, 12, 0, tzinfo=dt.UTC)


def _app(**kwargs):
    ajustes = AjustesWeb.desde_entorno(ENTORNO)
    app = crear_app(object(), ajustes, AccesoQueLoPermiteTodo(), _reloj)
    for ruta, funcion in kwargs.items():
        app.add_api_route(ruta, funcion)
    return app


def _cliente(app) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


# --- Ajustes ---------------------------------------------------------------------------


def test_ajustes_leen_las_variables():
    ajustes = AjustesWeb.desde_entorno(ENTORNO)
    assert (ajustes.puerto, ajustes.limite, ajustes.limite_max, ajustes.aviso) == (
        8000,
        50,
        200,
        "ninguno",
    )


@pytest.mark.parametrize("variable", sorted(ENTORNO))
def test_variable_faltante_se_nombra(variable):
    entorno = {k: v for k, v in ENTORNO.items() if k != variable}
    with pytest.raises(ErrorAjustes) as error:
        AjustesWeb.desde_entorno(entorno)
    assert error.value.variables == (variable,)
    assert variable in str(error.value)


@pytest.mark.parametrize(
    ("variable", "valor"),
    [
        ("OIP_WEB_PUERTO", "ocho mil"),
        ("OIP_WEB_PUERTO", "70000"),
        ("OIP_WEB_LIMITE", "0"),
        ("OIP_WEB_LIMITE", "-5"),
        ("OIP_WEB_INTENTOS", "5.5"),
        ("OIP_WEB_AVISO", "otro"),
        ("OIP_WEB_HOST", "  "),
    ],
)
def test_variable_invalida_se_nombra_sin_su_valor(variable, valor):
    with pytest.raises(ErrorAjustes) as error:
        AjustesWeb.desde_entorno({**ENTORNO, variable: valor})
    assert error.value.variables == (variable,)
    if valor.strip():
        assert valor not in str(error.value)


def test_limite_mayor_que_el_maximo_es_invalido():
    with pytest.raises(ErrorAjustes) as error:
        AjustesWeb.desde_entorno({**ENTORNO, "OIP_WEB_LIMITE": "300"})
    assert error.value.variables == ("OIP_WEB_LIMITE", "OIP_WEB_LIMITE_MAX")


def test_la_url_de_la_base_no_sale_en_el_repr():
    assert "oip_demo" not in repr(AjustesWeb.desde_entorno(ENTORNO))


# --- Aplicación ------------------------------------------------------------------------


@pytest.mark.parametrize("ruta", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_sin_rutas_de_documentacion(ruta):
    respuesta = _cliente(_app()).get(ruta)
    assert respuesta.status_code == 404
    assert respuesta.headers["content-type"] == "application/problem+json"


CABECERAS_ESPERADAS = {
    "content-security-policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
        "form-action 'self'"
    ),
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
    "x-robots-tag": "noindex",
}


def _datos(_: None = None) -> dict:
    return {"x": 1}


def _falla() -> None:
    raise RuntimeError("SELECT secreto FROM tabla conexion con clave secreta")


@pytest.mark.parametrize(
    ("metodo", "ruta"),
    [
        ("get", "/datos"),
        ("get", "/no-existe"),
        ("post", "/datos"),
        ("get", "/falla"),
        ("get", "/estaticos/oip.css"),
        ("get", "/estaticos/no-existe.css"),
    ],
)
def test_toda_respuesta_lleva_las_cabeceras(metodo, ruta):
    respuesta = getattr(_cliente(_app(**{"/datos": _datos, "/falla": _falla})), metodo)(ruta)
    for nombre, valor in CABECERAS_ESPERADAS.items():
        assert respuesta.headers[nombre] == valor, (ruta, nombre)
    if ruta.startswith("/estaticos"):
        assert "cache-control" not in respuesta.headers
    else:
        assert respuesta.headers["cache-control"] == "no-store"


def test_error_no_controlado_da_500_problem_json_sin_traza():
    respuesta = _cliente(_app(**{"/falla": _falla})).get("/falla")
    assert respuesta.status_code == 500
    assert respuesta.headers["content-type"] == "application/problem+json"
    assert respuesta.json() == {
        "type": "about:blank",
        "title": "Error interno",
        "status": 500,
        "detail": "No se pudo atender la solicitud.",
    }
    for rastro in ("SELECT", "postgresql", "clave", "Traceback", "RuntimeError"):
        assert rastro not in respuesta.text


def test_error_de_validacion_no_repite_el_valor():
    def con_parametro(n: int) -> dict:
        return {"n": n}

    respuesta = _cliente(_app(**{"/con": con_parametro})).get("/con", params={"n": "valor-raro"})
    assert respuesta.status_code == 422
    assert respuesta.headers["content-type"] == "application/problem+json"
    assert "valor-raro" not in respuesta.text


def test_metodo_no_permitido_conserva_allow():
    respuesta = _cliente(_app(**{"/datos": _datos})).post("/datos")
    assert respuesta.status_code == 405
    assert respuesta.headers["content-type"] == "application/problem+json"
    assert "GET" in respuesta.headers["allow"]


def test_estaticos_sirven_archivos_del_paquete():
    respuesta = _cliente(_app()).get("/estaticos/oip.css")
    assert respuesta.status_code == 200
    assert respuesta.headers["content-type"].startswith("text/css")


def test_las_dependencias_quedan_en_el_estado_de_la_app():
    acceso = AccesoQueNiegaTodo()
    app = crear_app(object(), AjustesWeb.desde_entorno(ENTORNO), acceso, _reloj)
    assert app.state.reloj() == _reloj()
    assert app.state.acceso is acceso


# --- oip web ---------------------------------------------------------------------------


def test_oip_web_sale_con_1_y_nombra_la_variable_que_falta():
    errores = io.StringIO()
    entorno = {k: v for k, v in ENTORNO.items() if k != "OIP_WEB_PUERTO"}
    llamadas = []
    codigo = main(["web"], entorno=entorno, errores=errores, servir=lambda *a: llamadas.append(a))
    assert codigo == 1
    assert "OIP_WEB_PUERTO" in errores.getvalue()
    assert "oip_demo" not in errores.getvalue()
    assert llamadas == []


def test_oip_web_arranca_el_servidor_con_host_y_puerto_de_los_ajustes(tmp_path):
    (tmp_path / "oip_web_usuarios").write_text(linea_usuario("ana", "clave-sintetica-1"), "utf-8")
    (tmp_path / "oip_api_tokens").write_text(generar_token("lector")[1], "utf-8")
    llamadas = []
    codigo = main(["web"], entorno=ENTORNO, servir=lambda *a: llamadas.append(a), secretos=tmp_path)
    assert codigo == 0
    ((app, host, puerto),) = llamadas
    assert (host, puerto) == ("0.0.0.0", 8000)  # noqa: S104
    assert _cliente(app).get("/docs").status_code == 404


# --- check-egress.sh sobre plantillas, CSS y JS ---------------------------------------

sin_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="sin bash")


def _egress(directorio: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [shutil.which("bash") or "bash", "scripts/check-egress.sh", directorio.as_posix()],
        cwd=RAIZ_REPO,
        capture_output=True,
        text=True,
        check=False,
    )


@sin_bash
@pytest.mark.parametrize("nombre", ["pagina.html", "estilo.css", "isla.js", "otra.py"])
def test_check_egress_falla_con_un_dominio_de_comercio_en_cualquier_archivo(tmp_path, nombre):
    (tmp_path / nombre).write_text('<a href="https://www.walmart.com/ip/1">x</a>\n', "utf-8")
    resultado = _egress(tmp_path)
    assert resultado.returncode == 1
    assert nombre in resultado.stdout


@sin_bash
def test_check_egress_pasa_con_plantillas_sin_comercios(tmp_path):
    (tmp_path / "pagina.html").write_text('<a href="/oportunidades">x</a>\n', "utf-8")
    (tmp_path / "estilo.css").write_text("body { color: black }\n", "utf-8")
    assert _egress(tmp_path).returncode == 0


@sin_bash
def test_check_egress_pasa_sobre_src():
    assert _egress(RAIZ_REPO / "src").returncode == 0
