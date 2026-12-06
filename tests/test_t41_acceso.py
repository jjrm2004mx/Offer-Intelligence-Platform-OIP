"""Pruebas de T41 de req-2026-0001-c-tablero: acceso, sesión, tokens y registro de negados.

Datos sintéticos: los usuarios, las contraseñas y los tokens se generan aquí con las funciones
del módulo sobre ``tmp_path``; nada consulta comercios.
"""

import datetime as dt
import io
import json
import logging

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.routing import Mount

from oip.cli import main
from oip.web.acceso import (
    Acceso,
    ErrorAcceso,
    generar_token,
    linea_usuario,
)
from oip.web.ajustes import AjustesWeb
from oip.web.app import crear_app

USUARIO = "ana"
CLAVE = "clave-sintetica-9f3"
CLAVE_MALA = "otra-clave-sintetica-7"
CONSULTA = "secreto=consulta-sintetica-77"
INTENTOS = 3
ENTORNO = {
    "OIP_WEB_HOST": "0.0.0.0",  # noqa: S104
    "OIP_WEB_PUERTO": "8000",
    "OIP_LECTURA_DATABASE_URL": "postgresql+psycopg://lector@db/oip_demo",
    "OIP_CONFIG": "config/oip-config.yaml",
    "OIP_WEB_LIMITE": "50",
    "OIP_WEB_LIMITE_MAX": "200",
    "OIP_WEB_CSV_MAX_FILAS": "10000",
    "OIP_WEB_SESION_HORAS": "12",
    "OIP_WEB_INTENTOS": str(INTENTOS),
    "OIP_WEB_VENTANA_INTENTOS_MIN": "15",
    "OIP_WEB_AVISO": "ninguno",
}
CAMPOS_DEL_REGISTRO = {"evento", "instante", "ruta", "metodo", "causa", "origen"}


@pytest.fixture(scope="module")
def secretos_generados():
    """Hashes generados una vez por módulo (scrypt es lento a propósito)."""
    token, linea_token = generar_token("lector")
    return linea_usuario(USUARIO, CLAVE), token, linea_token


class Reloj:
    def __init__(self) -> None:
        self.ahora = dt.datetime(2026, 12, 6, 12, 0, tzinfo=dt.UTC)

    def __call__(self) -> dt.datetime:
        return self.ahora

    def avanzar(self, **kwargs: float) -> None:
        self.ahora += dt.timedelta(**kwargs)


def _escribir(directorio, secretos_generados):
    (directorio / "oip_web_usuarios").write_text(secretos_generados[0] + "\n", "utf-8")
    (directorio / "oip_api_tokens").write_text(secretos_generados[2] + "\n", "utf-8")


@pytest.fixture
def reloj():
    return Reloj()


@pytest.fixture
def token(secretos_generados):
    return secretos_generados[1]


@pytest.fixture
def app(tmp_path, secretos_generados, reloj):
    _escribir(tmp_path, secretos_generados)
    ajustes = AjustesWeb.desde_entorno(ENTORNO)
    acceso = Acceso.desde_archivos(tmp_path, ajustes, reloj)
    app = crear_app(object(), ajustes, acceso, reloj)
    app.add_api_route("/pantalla-de-prueba", lambda: {"ok": True})
    app.add_api_route("/api/v1/prueba", lambda: {"ok": True})
    app.add_api_route("/api/v1/otra", lambda: {"ok": True}, methods=["POST"])
    return app


@pytest.fixture
def cliente(app):
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def registro(caplog):
    caplog.set_level(logging.INFO, logger="oip.acceso")

    def lineas():
        return [json.loads(r.getMessage()) for r in caplog.records if r.name == "oip.acceso"]

    return lineas


def _entrar(cliente, usuario=USUARIO, clave=CLAVE, **cabeceras):
    return cliente.post(
        "/entrar", data={"usuario": usuario, "contrasena": clave}, headers=cabeceras
    )


def _sin_secretos(registro, *prohibidos):
    for linea in registro():
        texto = json.dumps(linea)
        for valor in prohibidos:
            assert valor not in texto


# --- Toda ruta exige credenciales -------------------------------------------------------


def test_ninguna_ruta_responde_sin_credenciales(app, cliente):
    revisadas = 0
    for ruta in app.routes:
        if isinstance(ruta, Mount) or ruta.path == "/entrar":
            continue
        assert isinstance(ruta, APIRoute), ruta.path
        for metodo in ruta.methods:
            respuesta = cliente.request(metodo, ruta.path)
            assert respuesta.status_code in (401, 303), (metodo, ruta.path)
            revisadas += 1
    assert revisadas >= 4  # /salir y las tres de prueba


def test_html_sin_cookie_redirige_y_la_api_da_401(cliente):
    html = cliente.get("/pantalla-de-prueba")
    assert html.status_code == 303
    assert html.headers["location"] == "/entrar"
    api = cliente.get("/api/v1/prueba")
    assert api.status_code == 401
    assert api.headers["www-authenticate"] == "Bearer"
    assert api.headers["content-type"] == "application/problem+json"


def test_entrar_y_estaticos_no_piden_credenciales(cliente):
    assert cliente.get("/entrar").status_code == 200
    assert cliente.get("/estaticos/oip.css").status_code == 200


# --- Entrar, sesión y salir -------------------------------------------------------------


def test_contrasena_correcta_pone_la_cookie_y_abre_las_rutas(cliente, registro):
    respuesta = _entrar(cliente)
    assert respuesta.status_code == 303
    assert respuesta.headers["location"] == "/"
    cookie = respuesta.headers["set-cookie"].lower()
    assert cookie.startswith("oip_sesion=")
    for atributo in ("httponly", "samesite=strict", "path=/", "max-age=43200"):
        assert atributo in cookie
    assert "secure" not in cookie
    assert cliente.get("/pantalla-de-prueba").status_code == 200
    assert cliente.get("/api/v1/prueba").status_code == 200
    (linea,) = registro()
    assert linea["evento"] == "acceso_concedido"
    assert linea["usuario"] == USUARIO
    _sin_secretos(registro, CLAVE)


def test_usuario_inexistente_y_contrasena_incorrecta_responden_igual(cliente, registro):
    mala = _entrar(cliente, clave=CLAVE_MALA)
    inexistente = _entrar(cliente, usuario="nadie", clave=CLAVE)
    for respuesta in (mala, inexistente):
        assert respuesta.status_code == 401
        assert "Usuario o contraseña incorrectos" in respuesta.text
        assert "set-cookie" not in respuesta.headers
    assert mala.text == inexistente.text
    assert mala.headers["content-type"] == inexistente.headers["content-type"]
    lineas = registro()
    assert [x["causa"] for x in lineas] == ["credencial_invalida"] * 2
    assert lineas[0].keys() == lineas[1].keys()
    _sin_secretos(registro, CLAVE, CLAVE_MALA, "nadie", USUARIO)


def test_a_un_usuario_inexistente_tambien_se_le_verifica_un_hash(cliente, monkeypatch):
    llamadas = []
    import oip.web.acceso as modulo

    original = modulo._scrypt
    monkeypatch.setattr(modulo, "_scrypt", lambda *a: llamadas.append(a) or original(*a))
    _entrar(cliente, usuario="nadie")
    assert len(llamadas) == 1


def test_formulario_vacio_o_sin_campos_es_credencial_invalida(cliente):
    assert cliente.post("/entrar", data={"otro": "x"}).status_code == 401
    assert cliente.post("/entrar", data={"usuario": USUARIO}).status_code == 401


def test_el_formulario_exige_su_tipo_y_un_tamano_razonable(cliente):
    assert cliente.post("/entrar", json={"usuario": USUARIO}).status_code == 400
    grande = {"usuario": USUARIO, "contrasena": "x" * 20000}
    assert cliente.post("/entrar", data=grande).status_code == 400


def test_la_sesion_vence_a_las_horas_del_ajuste(cliente, reloj, registro):
    _entrar(cliente)
    reloj.avanzar(hours=11, minutes=59)
    assert cliente.get("/pantalla-de-prueba").status_code == 200
    reloj.avanzar(minutes=1)
    respuesta = cliente.get("/pantalla-de-prueba")
    assert respuesta.status_code == 303
    assert registro()[-1]["causa"] == "sesion_vencida"
    assert cliente.get("/pantalla-de-prueba").status_code == 303


def test_salir_borra_la_sesion(cliente, registro):
    _entrar(cliente)
    respuesta = cliente.post("/salir")
    assert respuesta.status_code == 303
    assert respuesta.headers["location"] == "/entrar"
    assert "oip_sesion" in respuesta.headers["set-cookie"]
    assert cliente.get("/pantalla-de-prueba").status_code == 303
    assert [x["evento"] for x in registro()][:2] == ["acceso_concedido", "salida"]


def test_una_cookie_inventada_es_sesion_vencida(cliente, registro):
    cliente.cookies.set("oip_sesion", "inventada")
    assert cliente.get("/pantalla-de-prueba").status_code == 303
    assert registro()[-1]["causa"] == "sesion_vencida"


# --- Límite de intentos -----------------------------------------------------------------


def test_tras_los_intentos_fallidos_responde_429_aun_con_la_clave_buena(cliente, reloj, registro):
    for _ in range(INTENTOS):
        assert _entrar(cliente, clave=CLAVE_MALA).status_code == 401
    bloqueada = _entrar(cliente)
    assert bloqueada.status_code == 429
    assert "set-cookie" not in bloqueada.headers
    assert registro()[-1]["causa"] == "demasiados_intentos"
    reloj.avanzar(minutes=14)
    assert _entrar(cliente).status_code == 429
    reloj.avanzar(minutes=2)
    assert _entrar(cliente).status_code == 303


def test_solicitudes_simultaneas_no_saltan_el_limite_de_intentos(app):
    import asyncio

    import httpx

    async def correr():
        transporte = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transporte, base_url="http://testserver") as c:
            envios = [
                c.post("/entrar", data={"usuario": USUARIO, "contrasena": f"{CLAVE_MALA}-{i}"})
                for i in range(30)
            ]
            return await asyncio.gather(*envios)

    estados = sorted(r.status_code for r in asyncio.run(correr()))
    assert estados == [401] * INTENTOS + [429] * (30 - INTENTOS)


def test_un_formulario_invalido_no_deja_el_intento_apartado(cliente):
    for _ in range(INTENTOS + 2):
        assert cliente.post("/entrar", json={"usuario": USUARIO}).status_code == 400
    assert _entrar(cliente).status_code == 303


def test_los_intentos_bloqueados_no_extienden_la_ventana(cliente, reloj):
    for _ in range(INTENTOS):
        _entrar(cliente, clave=CLAVE_MALA)
    reloj.avanzar(minutes=10)
    assert _entrar(cliente).status_code == 429
    reloj.avanzar(minutes=6)  # 16 min desde el primer fallo
    assert _entrar(cliente).status_code == 303


# --- Origin -----------------------------------------------------------------------------


def test_origin_ajeno_da_403_y_se_registra(cliente, registro):
    for origen in ("http://sitio-ajeno.example", "null"):
        assert _entrar(cliente, Origin=origen).status_code == 403
    assert [x["causa"] for x in registro()] == ["origen_invalido"] * 2
    assert cliente.get("/pantalla-de-prueba").status_code == 303  # no se abrió sesión


def test_origin_propio_o_ausente_pasa(cliente):
    assert _entrar(cliente, Origin="http://testserver").status_code == 303


def test_salir_con_origin_ajeno_da_403(cliente):
    _entrar(cliente)
    assert (
        cliente.post("/salir", headers={"Origin": "http://sitio-ajeno.example"}).status_code == 403
    )
    assert cliente.get("/pantalla-de-prueba").status_code == 200


# --- Tokens -----------------------------------------------------------------------------


def test_token_valido_abre_la_api_e_invalido_da_401(cliente, token, registro):
    ok = cliente.get("/api/v1/prueba", headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200
    minuscula = cliente.get("/api/v1/prueba", headers={"Authorization": f"bearer {token}"})
    assert minuscula.status_code == 200
    mal = "token-sintetico-incorrecto"
    for valor in (f"Bearer {mal}", "Bearer", f"Basic {token}", token):
        respuesta = cliente.get("/api/v1/prueba", headers={"Authorization": valor})
        assert respuesta.status_code == 401
        assert respuesta.headers["www-authenticate"] == "Bearer"
    assert {x["causa"] for x in registro()} == {"credencial_invalida"}
    _sin_secretos(registro, token, mal)


# --- Registro de negados ----------------------------------------------------------------


def test_cada_causa_se_registra_con_sus_campos_y_sin_credenciales(cliente, token, reloj, registro):
    mala = "token-sintetico-incorrecto"
    cliente.get(f"/api/v1/prueba?{CONSULTA}")  # sin_credencial
    cliente.get(f"/api/v1/prueba?{CONSULTA}", headers={"Authorization": f"Bearer {mala}"})
    cliente.cookies.set("oip_sesion", "vieja")
    cliente.get(f"/pantalla-de-prueba?{CONSULTA}")  # sesion_vencida
    cliente.cookies.clear()
    _entrar(cliente, usuario="intruso", clave=CLAVE_MALA, Origin="http://sitio-ajeno.example")
    for _ in range(INTENTOS):
        _entrar(cliente, usuario="intruso", clave=CLAVE_MALA)
    _entrar(cliente, usuario="intruso", clave=CLAVE_MALA)  # demasiados_intentos
    negados = [x for x in registro() if x["evento"] == "acceso_negado"]
    assert {x["causa"] for x in negados} == {
        "sin_credencial",
        "credencial_invalida",
        "sesion_vencida",
        "origen_invalido",
        "demasiados_intentos",
    }
    for linea in negados:
        assert linea.keys() == CAMPOS_DEL_REGISTRO
        assert linea["instante"] == "2026-12-06T12:00:00+00:00"
        assert linea["origen"] == "testclient"
        assert "?" not in linea["ruta"]
    assert negados[0]["ruta"] == "/api/v1/prueba"
    assert negados[0]["metodo"] == "GET"
    _sin_secretos(
        registro, token, mala, CLAVE_MALA, CLAVE, "intruso", "consulta-sintetica", "secreto="
    )


# --- Archivos de secretos ---------------------------------------------------------------


def _ajustes():
    return AjustesWeb.desde_entorno(ENTORNO)


@pytest.mark.parametrize("contenido", ["", "\n  \n"])
def test_secreto_vacio_detiene_el_arranque(tmp_path, secretos_generados, contenido):
    _escribir(tmp_path, secretos_generados)
    (tmp_path / "oip_api_tokens").write_text(contenido, "utf-8")
    with pytest.raises(ErrorAcceso, match="oip_api_tokens"):
        Acceso.desde_archivos(tmp_path, _ajustes(), Reloj())


def test_secreto_ausente_detiene_el_arranque(tmp_path, secretos_generados):
    _escribir(tmp_path, secretos_generados)
    (tmp_path / "oip_web_usuarios").unlink()
    with pytest.raises(ErrorAcceso, match="oip_web_usuarios"):
        Acceso.desde_archivos(tmp_path, _ajustes(), Reloj())


@pytest.mark.parametrize(
    ("archivo", "linea"),
    [
        ("oip_web_usuarios", "ana:scrypt$32768$8$1$c2Fs$aGFzaA=="),
        ("oip_web_usuarios", "ana-sin-hash"),
        ("oip_web_usuarios", "ana:md5$x"),
        ("oip_web_usuarios", "ana:scrypt$32768$8$1$***$***$***"),
        ("oip_api_tokens", "lector:sha256$corto"),
        ("oip_api_tokens", "lector:md5$" + "a" * 64),
        ("oip_api_tokens", "sin-separador"),
    ],
)
def test_linea_mal_formada_detiene_el_arranque_sin_mostrarla(
    tmp_path, secretos_generados, archivo, linea
):
    _escribir(tmp_path, secretos_generados)
    (tmp_path / archivo).write_text(linea + "\n", "utf-8")
    with pytest.raises(ErrorAcceso) as error:
        Acceso.desde_archivos(tmp_path, _ajustes(), Reloj())
    assert archivo in str(error.value)
    assert "línea 1" in str(error.value)
    assert linea not in str(error.value)


def test_lineas_duplicadas_o_binarias_no_pasan(tmp_path, secretos_generados):
    _escribir(tmp_path, secretos_generados)
    (tmp_path / "oip_api_tokens").write_text(
        "\n".join([secretos_generados[2]] * 2), encoding="utf-8"
    )
    with pytest.raises(ErrorAcceso, match="línea 2"):
        Acceso.desde_archivos(tmp_path, _ajustes(), Reloj())
    (tmp_path / "oip_api_tokens").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ErrorAcceso, match="UTF-8"):
        Acceso.desde_archivos(tmp_path, _ajustes(), Reloj())


def test_las_funciones_generan_el_formato_de_ctr_12():
    linea = linea_usuario("ana.b", CLAVE)
    nombre, _, resto = linea.partition(":")
    esquema, n, r, p, sal, hash_ = resto.split("$")
    assert (nombre, esquema, n, r, p) == ("ana.b", "scrypt", "32768", "8", "1")
    assert len(sal) == 24 and len(hash_) == 44  # base64 de 16 y de 32 bytes
    assert CLAVE not in linea
    token, linea_token = generar_token("lector")
    assert (
        linea_token.startswith("lector:sha256$") and len(linea_token) == len("lector:sha256$") + 64
    )
    assert token not in linea_token
    for malo in ("", "con espacio", "a:b", "x" * 65):
        with pytest.raises(ErrorAcceso):
            linea_usuario(malo, CLAVE)
        with pytest.raises(ErrorAcceso):
            generar_token(malo)
    with pytest.raises(ErrorAcceso):
        linea_usuario("ana", "")


# --- oip acceso -------------------------------------------------------------------------


def _lector(*respuestas):
    pendientes = list(respuestas)
    return lambda _mensaje: pendientes.pop(0)


def test_oip_acceso_contrasena_imprime_solo_la_linea(tmp_path, secretos_generados, reloj):
    salida, errores = io.StringIO(), io.StringIO()
    codigo = main(
        ["acceso", "contrasena", "luis"],
        salida=salida,
        errores=errores,
        leer_contrasena=_lector(CLAVE, CLAVE),
    )
    assert codigo == 0
    linea = salida.getvalue().strip()
    assert linea.startswith("luis:scrypt$") and CLAVE not in salida.getvalue()
    assert errores.getvalue() == ""
    (tmp_path / "oip_web_usuarios").write_text(linea, "utf-8")
    (tmp_path / "oip_api_tokens").write_text(secretos_generados[2], "utf-8")
    ajustes = _ajustes()
    acceso = Acceso.desde_archivos(tmp_path, ajustes, reloj)
    cliente = TestClient(crear_app(None, ajustes, acceso, reloj), follow_redirects=False)
    assert _entrar(cliente, usuario="luis").status_code == 303


def test_oip_acceso_contrasena_con_dos_distintas_o_vacia_sale_con_1():
    for respuestas in ((CLAVE, CLAVE_MALA), ("", "")):
        salida, errores = io.StringIO(), io.StringIO()
        codigo = main(
            ["acceso", "contrasena", "luis"],
            salida=salida,
            errores=errores,
            leer_contrasena=_lector(*respuestas),
        )
        assert codigo == 1
        assert salida.getvalue() == ""
        assert CLAVE not in errores.getvalue() + salida.getvalue()


def test_oip_acceso_nombre_invalido_sale_con_1():
    errores = io.StringIO()
    codigo = main(["acceso", "token", "con espacio"], salida=io.StringIO(), errores=errores)
    assert codigo == 1
    assert "nombre" in errores.getvalue()


def test_oip_acceso_token_muestra_el_token_una_vez_y_la_linea(tmp_path, secretos_generados, reloj):
    salida = io.StringIO()
    assert main(["acceso", "token", "movil"], salida=salida) == 0
    (primera, linea) = salida.getvalue().strip().splitlines()
    token = primera.rsplit(" ", 1)[1]
    assert linea.startswith("movil:sha256$") and token not in linea
    (tmp_path / "oip_web_usuarios").write_text(secretos_generados[0], "utf-8")
    (tmp_path / "oip_api_tokens").write_text(linea, "utf-8")
    ajustes = _ajustes()
    acceso = Acceso.desde_archivos(tmp_path, ajustes, reloj)
    app = crear_app(None, ajustes, acceso, reloj)
    app.add_api_route("/api/v1/prueba", lambda: {"ok": True})
    respuesta = TestClient(app).get("/api/v1/prueba", headers={"Authorization": f"Bearer {token}"})
    assert respuesta.status_code == 200


# --- oip web conecta el acceso ----------------------------------------------------------


def test_oip_web_conecta_el_acceso_real(tmp_path, secretos_generados):
    _escribir(tmp_path, secretos_generados)
    llamadas = []
    codigo = main(["web"], entorno=ENTORNO, servir=lambda *a: llamadas.append(a), secretos=tmp_path)
    assert codigo == 0
    ((app, host, puerto),) = llamadas
    assert (host, puerto) == ("0.0.0.0", 8000)  # noqa: S104
    assert isinstance(app.state.acceso, Acceso)
    assert TestClient(app, follow_redirects=False).post("/salir").status_code == 303


@pytest.mark.parametrize("archivo", ["oip_web_usuarios", "oip_api_tokens"])
@pytest.mark.parametrize("contenido", [None, "", "texto-secreto-sintetico-mal-formado"])
def test_oip_web_sale_con_1_si_un_secreto_no_sirve(
    tmp_path, secretos_generados, archivo, contenido
):
    _escribir(tmp_path, secretos_generados)
    if contenido is None:
        (tmp_path / archivo).unlink()
    else:
        (tmp_path / archivo).write_text(contenido, "utf-8")
    errores = io.StringIO()
    llamadas = []
    codigo = main(
        ["web"],
        entorno=ENTORNO,
        errores=errores,
        servir=lambda *a: llamadas.append(a),
        secretos=tmp_path,
    )
    assert codigo == 1
    assert archivo in errores.getvalue()
    assert "texto-secreto-sintetico" not in errores.getvalue()
    assert llamadas == []
