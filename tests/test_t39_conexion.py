"""T39: ``url_de_conexion`` con otra variable (la de la lectura; design.md §5, RNF-8).

Sin base: solo el armado de la URL. Los datos son sintéticos.
"""

import re
from pathlib import Path

import pytest

from oip.persistencia.lectura.postgres import (
    ARCHIVO_SECRETO_LECTURA,
    CONEXIONES_LECTURA,
    VARIABLE_URL_LECTURA,
    crear_motor_lectura,
)
from oip.persistencia.repositorios import ErrorDeConexion, url_de_conexion

LECTURA = "OIP_LECTURA_DATABASE_URL"
URL = "postgresql://oip_lector@localhost:5432/oip_demo"
CONTRASENA = "contrasena-secreta-t39"
MIGRACION_ROL = Path(__file__).parents[1] / "migrations" / "versions" / "0006_rol_lector.py"


def test_las_constantes_de_la_lectura():
    assert VARIABLE_URL_LECTURA == LECTURA
    assert str(ARCHIVO_SECRETO_LECTURA).replace("\\", "/") == "/run/secrets/oip_lector_password"


def test_lee_la_variable_pedida_y_no_oip_database_url():
    entorno = {LECTURA: URL, "OIP_DATABASE_URL": "postgresql://dueno@otro:5432/oip"}
    url = url_de_conexion(entorno, archivo_secreto=None, variable=LECTURA)
    assert (url.username, url.host, url.database) == ("oip_lector", "localhost", "oip_demo")
    assert url.drivername == "postgresql+psycopg"


def test_con_la_variable_pedida_no_cae_en_oip_database_url():
    with pytest.raises(ErrorDeConexion) as error:
        url_de_conexion({"OIP_DATABASE_URL": URL}, archivo_secreto=None, variable=LECTURA)
    assert LECTURA in str(error.value)
    assert "OIP_DATABASE_URL" not in str(error.value)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://oip_lector:" + CONTRASENA + "@localhost/oip_demo",
        f"postgresql://oip_lector@localhost/oip_demo?password={CONTRASENA}",
        f"postgresql://oip_lector@localhost/oip_demo?PassFile=/tmp/{CONTRASENA}",
    ],
)
def test_rechaza_la_contrasena_nombrando_la_variable_sin_eco(url):
    with pytest.raises(ErrorDeConexion) as error:
        url_de_conexion({LECTURA: url}, archivo_secreto=None, variable=LECTURA)
    texto = str(error.value)
    assert LECTURA in texto and "OIP_DATABASE_URL" not in texto
    assert CONTRASENA not in texto and "localhost" not in texto


def test_un_secreto_vacio_da_error_de_conexion(tmp_path):
    secreto = tmp_path / "oip_lector_password"
    secreto.write_text("\n", encoding="utf-8")
    with pytest.raises(ErrorDeConexion):
        url_de_conexion({LECTURA: URL}, archivo_secreto=secreto, variable=LECTURA)


def test_la_contrasena_sale_del_secreto(tmp_path):
    secreto = tmp_path / "oip_lector_password"
    secreto.write_text(CONTRASENA + "\n", encoding="utf-8")
    url = url_de_conexion({LECTURA: URL}, archivo_secreto=secreto, variable=LECTURA)
    assert url.password == CONTRASENA
    assert CONTRASENA not in repr(url)


def test_sin_el_parametro_todo_sigue_igual(tmp_path):
    entorno = {"OIP_DATABASE_URL": URL, LECTURA: "no es una url"}
    assert url_de_conexion(entorno, archivo_secreto=None).database == "oip_demo"
    with pytest.raises(ErrorDeConexion) as error:
        url_de_conexion({}, archivo_secreto=None)
    assert "OIP_DATABASE_URL" in str(error.value)


def test_el_tablero_no_abre_mas_conexiones_de_las_que_admite_su_rol():
    """Con muchas pestañas a la vez, la página de más espera: no recibe un error de la base."""
    limite = re.search(r"CONNECTION LIMIT (\d+)", MIGRACION_ROL.read_text(encoding="utf-8"))
    motor = crear_motor_lectura({LECTURA: URL}, archivo_secreto=None)
    abiertas = motor.pool.size() + motor.pool._max_overflow
    assert abiertas == CONEXIONES_LECTURA < int(limite[1])


def test_crear_motor_lectura_pide_su_variable_y_no_la_de_b(monkeypatch):
    monkeypatch.setenv("OIP_DATABASE_URL", URL)
    monkeypatch.delenv(LECTURA, raising=False)
    with pytest.raises(ErrorDeConexion) as error:
        crear_motor_lectura()
    assert LECTURA in str(error.value)
