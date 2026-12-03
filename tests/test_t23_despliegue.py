"""Pruebas de T23 que se pueden correr sin Podman: ``deploy/``, el runbook, el logger de
``psycopg`` y la guarda de ``0003`` en el SQL sin conexión (CMP-23; RNF-8, RNF-10; DEC-178,
DEC-179, DEC-272; decisión 32 del #34).

Lo que necesita el host (construir la imagen, correr los Quadlets, la PoC y las pruebas de
integración contra la base de Rocky) es la casilla 23.2 y lo verifica Jesús con
``docs/operacion/runbook.md``.
"""

from __future__ import annotations

import io
import logging
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from oip.cli import main
from oip.persistencia.repositorios import RepositorioMemoria
from oip.persistencia.repositorios.conexion import (
    ARCHIVO_SECRETO,
    LOGGER_PSYCOPG,
    fijar_log_de_psycopg,
    url_de_conexion,
)

RAIZ = Path(__file__).resolve().parent.parent
DEPLOY = RAIZ / "deploy"
QUADLET = DEPLOY / "quadlet"
RUNBOOK = RAIZ / "docs" / "operacion" / "runbook.md"
SECRETO = "oip_db_password"

_SECCIONES = {"Unit", "Container", "Service", "Install", "Network", "Volume"}
#: Todas las interfaces, armado para no escribir el literal (ruff S104).
_TODAS = ".".join(["0"] * 4)
_PALABRAS_SECRETAS = re.compile(r"PASS|SECRET|TOKEN|KEY|CREDENTIAL", re.IGNORECASE)


def _unidad(nombre: str) -> list[tuple[str, str, str]]:
    """(sección, clave, valor) de un Quadlet. Falla si una línea no es INI de systemd."""
    entradas: list[tuple[str, str, str]] = []
    seccion: str | None = None
    for numero, linea in enumerate((QUADLET / nombre).read_text(encoding="utf-8").splitlines(), 1):
        texto = linea.strip()
        if not texto or texto.startswith(("#", ";")):
            continue
        if texto.startswith("["):
            assert re.fullmatch(r"\[[A-Za-z]+\]", texto), f"{nombre}:{numero}"
            seccion = texto[1:-1]
            assert seccion in _SECCIONES, f"{nombre}:{numero}: sección {seccion}"
            continue
        assert seccion is not None, f"{nombre}:{numero}: clave fuera de sección"
        clave, igual, valor = texto.partition("=")
        assert igual and re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", clave), f"{nombre}:{numero}"
        entradas.append((seccion, clave, valor))
    return entradas


def _valores(nombre: str, seccion: str, clave: str) -> list[str]:
    return [v for s, k, v in _unidad(nombre) if s == seccion and k == clave]


def _entorno(nombre: str) -> dict[str, str]:
    return dict(v.split("=", 1) for v in _valores(nombre, "Container", "Environment"))


QUADLETS = sorted(p.name for p in QUADLET.iterdir())


def test_estan_los_quadlets_de_t23():
    assert QUADLETS == [
        "oip-core.network",
        "oip-db-datos.volume",
        "oip-db.container",
        "oip-migraciones.container",
    ]


@pytest.mark.parametrize("nombre", QUADLETS)
def test_cada_quadlet_es_ini_valido_y_tiene_su_seccion(nombre):
    tipo = {".container": "Container", ".network": "Network", ".volume": "Volume"}
    secciones = {s for s, _, _ in _unidad(nombre)}
    assert tipo[Path(nombre).suffix] in secciones


@pytest.mark.parametrize("nombre", QUADLETS)
def test_ningun_puerto_sale_de_127_0_0_1(nombre):
    # DEC-178: todos los puertos en 127.0.0.1, también los que no son de la base.
    for puerto in _valores(nombre, "Container", "PublishPort"):
        assert re.fullmatch(r"127\.0\.0\.1:\d+:\d+(/tcp)?", puerto), puerto
    assert _TODAS not in (QUADLET / nombre).read_text(encoding="utf-8")


def test_oip_db_fija_la_imagen_por_digest_y_no_hace_pull():
    imagen = _valores("oip-db.container", "Container", "Image")
    assert imagen == [
        "docker.io/timescale/timescaledb@sha256:"
        "2f190aac33a7ee3913e104082e7ec953d3183b3e228331a11de359b00e413843"
    ]
    assert _valores("oip-db.container", "Container", "Pull") == ["never"]
    assert _valores("oip-db.container", "Container", "PublishPort") == ["127.0.0.1:5432:5432"]
    assert _valores("oip-db.container", "Container", "ContainerName") == ["oip-db"]


def test_oip_db_toma_la_contrasena_del_secreto_y_sin_valor_en_claro():
    secreto = f"{SECRETO},type=mount,target={ARCHIVO_SECRETO}"
    assert _valores("oip-db.container", "Container", "Secret") == [secreto]
    entorno = _entorno("oip-db.container")
    assert entorno["POSTGRES_PASSWORD_FILE"] == str(ARCHIVO_SECRETO)
    assert "POSTGRES_PASSWORD" not in entorno
    assert entorno["POSTGRES_USER"] == "oip"
    assert entorno["POSTGRES_DB"] == "oip"


def test_oip_db_guarda_los_datos_en_el_volumen_con_nombre():
    assert _valores("oip-db.container", "Container", "Volume") == [
        "oip-db-datos.volume:/var/lib/postgresql/data"
    ]
    assert _valores("oip-db-datos.volume", "Volume", "VolumeName") == ["oip-db-datos"]
    assert _valores("oip-core.network", "Network", "NetworkName") == ["oip-core"]
    assert not _valores("oip-core.network", "Network", "Subnet")  # trampa T-04


def test_oip_db_espera_por_tcp_en_127_0_0_1():
    assert _valores("oip-db.container", "Container", "HealthCmd") == [
        "pg_isready -h 127.0.0.1 -U oip -d oip"
    ]


def test_las_migraciones_son_una_sola_ejecucion_despues_de_oip_db():
    nombre = "oip-migraciones.container"
    # Wants= y After= son la única relación con oip-db: sin Requires, BindsTo, PartOf ni
    # Requisite, reiniciar oip-db no debe volver a migrar sin respaldo (T23-1, #34).
    assert _valores(nombre, "Unit", "Wants") == ["oip-db.service"]
    assert _valores(nombre, "Unit", "After") == ["oip-db.service"]
    for clave in ("Requires", "BindsTo", "PartOf", "Requisite"):
        assert _valores(nombre, "Unit", clave) == [], clave
    assert _valores(nombre, "Service", "Type") == ["oneshot"]
    assert _valores(nombre, "Container", "Exec") == ["alembic -c /app/alembic.ini upgrade head"]
    assert _valores(nombre, "Container", "Image") == ["localhost/oip-core:latest"]
    assert _valores(nombre, "Container", "Secret") == [
        f"{SECRETO},type=mount,target={ARCHIVO_SECRETO}"
    ]
    # Sin [Install]: no migra sola al arrancar el host, sin el respaldo previo (DEC-179).
    assert not [s for s, _, _ in _unidad(nombre) if s == "Install"]
    (espera,) = _valores(nombre, "Service", "ExecStartPre")
    assert "pg_isready" in espera and "-h 127.0.0.1" in espera
    assert "$(" not in espera.replace("$$(", "")  # systemd: $ literal como $$


def test_la_url_de_las_migraciones_va_sin_contrasena_y_la_acepta_la_conexion():
    url_texto = _entorno("oip-migraciones.container")["OIP_DATABASE_URL"]
    url = url_de_conexion({"OIP_DATABASE_URL": url_texto}, archivo_secreto=None)
    assert (url.username, url.password, url.host, url.port, url.database) == (
        "oip",
        None,
        "oip-db",
        5432,
        "oip",
    )


# --- Containerfile ------------------------------------------------------------------------


def _containerfile() -> list[str]:
    texto = (DEPLOY / "Containerfile").read_text(encoding="utf-8")
    texto = texto.replace("\\\n", " ")
    return [li.strip() for li in texto.splitlines() if li.strip() and not li.startswith("#")]


def test_containerfile_python_3_12_y_usuario_sin_privilegios():
    instrucciones = _containerfile()
    assert instrucciones[0] == "FROM docker.io/library/python:3.12-slim"  # RNF-10
    usuarios = [i.split()[1] for i in instrucciones if i.startswith("USER ")]
    assert usuarios and usuarios[-1] not in {"root", "0"}
    assert instrucciones[-1] == 'CMD ["oip", "--help"]'


def test_containerfile_sin_secretos_en_env_ni_arg():
    for instruccion in _containerfile():
        if instruccion.startswith(("ENV ", "ARG ", "LABEL ")):
            assert not _PALABRAS_SECRETAS.search(instruccion), instruccion
        assert "--secret" not in instruccion
        assert "postgresql://" not in instruccion


def test_containerfile_no_copia_config_ni_el_repo_entero():
    copias = [i.split()[1:-1] for i in _containerfile() if i.startswith(("COPY ", "ADD "))]
    origenes = {o for copia in copias for o in copia}
    assert origenes == {"pyproject.toml", "README.md", "src", "alembic.ini", "migrations"}
    assert not [i for i in _containerfile() if i.startswith("ADD ")]


def test_containerignore_deja_fuera_config_y_los_secretos():
    reglas = {
        li.strip()
        for li in (RAIZ / ".containerignore").read_text(encoding="utf-8").splitlines()
        if li.strip() and not li.startswith("#")
    }
    assert {"config", ".git", ".venv", ".env", ".env.*", "secrets", "*.key", "*.pem"} <= reglas


# --- deploy/oip-contenedor.sh ---------------------------------------------------------------

SCRIPT = DEPLOY / "oip-contenedor.sh"


@pytest.mark.skipif(shutil.which("bash") is None, reason="sin bash")
def test_el_script_es_bash_valido():
    salida = subprocess.run(  # noqa: S603
        ["bash", "-n", str(SCRIPT)],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert salida.returncode == 0, salida.stderr


def test_el_script_monta_config_en_solo_lectura_sin_puertos_ni_contrasena():
    texto = SCRIPT.read_text(encoding="utf-8")
    assert "\r" not in texto  # trampa T-11
    assert '"${config}:/app/config:ro,Z"' in texto
    assert '"${datos}:/datos:ro,Z"' in texto
    assert f"--secret {SECRETO},type=mount,target={ARCHIVO_SECRETO}" in texto
    assert "OIP_DATABASE_URL=postgresql://oip@oip-db:5432/${base}" in texto
    assert not re.search(r"(^|\s)(-p|--publish)(\s|=)", texto)
    assert "showsecret" not in texto


# --- Runbook (DEC-183) ----------------------------------------------------------------------


def test_el_runbook_tiene_la_tabla_los_volumenes_y_las_notas():
    texto = RUNBOOK.read_text(encoding="utf-8")
    for necesario in (
        "oip-db",
        "oip-migraciones",
        "oip-core",
        "oip-db-datos",
        SECRETO,
        "127.0.0.1:5432",
        "Volúmenes que nunca se borran",
        "pg_dump",
        ":rollback-",
        "oip config cargar",
        "oip cargar",
        "pytest -m integracion",
        "pg_isready -h 127.0.0.1",
        "No subir `psycopg` a DEBUG en producción",
        "No bajar `0003` con rechazos guardados",
        "sha256:2f190aac33a7ee3913e104082e7ec953d3183b3e228331a11de359b00e413843",
        "podman image inspect --format '{{json .RepoDigests}}'",
    ):
        assert necesario in texto, necesario


def test_el_runbook_no_publica_puertos_fuera_de_127_0_0_1_ni_trae_credenciales():
    texto = RUNBOOK.read_text(encoding="utf-8")
    assert _TODAS not in texto
    assert not re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}:\d+", texto.replace("127.0.0.1:", ""))
    assert not re.search(r"postgresql(\+psycopg)?://[^@\s/]+:[^@\s/]+@", texto)
    assert not re.search(r"(PGPASSWORD|POSTGRES_PASSWORD)=['\"]?[A-Za-z0-9]", texto)


def test_el_runbook_no_consulta_comercios():
    texto = RUNBOOK.read_text(encoding="utf-8").lower()
    for dominio in (
        "homedepot.",
        "walmart.",
        "target.com",
        "bestbuy.",
        "gamestop.",
        "nintendo.",
        "amazon.com",
    ):
        assert dominio not in texto
    # Ningún bloque de comandos usa un cliente HTTP (la tabla de trampas sí nombra curl).
    bloques = re.findall(r"```bash\n(.*?)```", texto, re.DOTALL)
    assert bloques
    for bloque in bloques:
        assert not re.search(r"\b(curl|wget|http)\b", bloque), bloque


# --- Logger de psycopg en WARNING (decisión 32 del #34, punto 4) ----------------------------


@pytest.fixture
def psycopg_en_debug():
    logger = logging.getLogger(LOGGER_PSYCOPG)
    nivel = logger.level
    logger.setLevel(logging.DEBUG)
    try:
        yield logger
    finally:
        logger.setLevel(nivel)


def test_fijar_log_de_psycopg_lo_deja_en_warning(psycopg_en_debug):
    otro = logging.getLogger("oip.prueba_t23")
    antes = otro.level
    fijar_log_de_psycopg()
    assert psycopg_en_debug.level == logging.WARNING
    assert not psycopg_en_debug.isEnabledFor(logging.INFO)
    assert otro.level == antes


@pytest.mark.parametrize("argv", [["config", "cargar", "no-existe.yaml"], ["--version-mala"]])
def test_el_arranque_de_oip_fija_psycopg_en_warning(psycopg_en_debug, argv):
    repo = RepositorioMemoria()
    main(argv, repositorio=lambda: repo, salida=io.StringIO(), errores=io.StringIO())
    assert psycopg_en_debug.level == logging.WARNING


def test_el_arranque_de_las_migraciones_fija_psycopg_en_warning(psycopg_en_debug):
    config = Config(str(RAIZ / "alembic.ini"), output_buffer=io.StringIO())
    command.upgrade(config, "0001_esquema", sql=True)
    assert psycopg_en_debug.level == logging.WARNING


# --- env.py arma la URL con url_de_conexion (RNF-8) -----------------------------------------


def test_las_migraciones_rechazan_una_url_con_contrasena_sin_mostrarla(monkeypatch):
    clave = "ClaveFalsa" + "T23x"
    # Armada por partes para que el escaneo de credenciales del repo (T05) no la tome.
    url = "postgresql://" + "oip:" + clave + "@db.example.com:5432/oip"
    monkeypatch.setenv("OIP_DATABASE_URL", url)
    config = Config(str(RAIZ / "alembic.ini"), output_buffer=io.StringIO())
    with pytest.raises(RuntimeError) as error:
        command.upgrade(config, "head")
    assert "no debe llevar la contraseña" in str(error.value)
    assert clave not in str(error.value)
    assert error.value.__cause__ is None
    assert error.value.__context__ is None


# --- 0003 se niega a bajar con rechazos guardados (DEC-272) ---------------------------------


def test_0003_revisa_los_rechazos_antes_de_tocar_nada_al_bajar():
    salida = io.StringIO()
    config = Config(str(RAIZ / "alembic.ini"), output_buffer=salida)
    command.downgrade(config, "0003_registro_de_rechazo:0002_hypertables", sql=True)
    sql = salida.getvalue()
    guarda = sql.index("IF EXISTS (SELECT 1 FROM evaluation WHERE result = 'RECHAZADA_VALIDACION')")
    assert "RAISE EXCEPTION '0003_registro_de_rechazo solo se revierte sin rechazos" in sql
    assert guarda < sql.index("DROP VIEW open_opportunity")
    assert guarda < sql.index("ALTER TABLE evaluation DROP COLUMN line_number")
