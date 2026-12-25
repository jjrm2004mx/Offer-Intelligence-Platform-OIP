"""Pruebas de T23 que se pueden correr sin Podman: ``deploy/``, el runbook, el logger de
``psycopg`` y la guarda de ``0003`` en el SQL sin conexión (CMP-23; RNF-8, RNF-10; DEC-178,
DEC-179, DEC-272; decisión 32 del #34), de T29 (DEC-299 a DEC-301, DEC-312) y de T33
(DEC-315, DEC-316).

Lo que necesita el host (construir la imagen, correr los Quadlets, la PoC y las pruebas de
integración contra la base de Rocky) es la casilla 23.2 y lo verifica Jesús con
``docs/operacion/runbook.md``.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from oip.cli import main
from oip.persistencia.avisos.tablas import metadata as metadata_avisos
from oip.persistencia.repositorios import RepositorioMemoria
from oip.persistencia.repositorios.conexion import (
    ARCHIVO_SECRETO,
    LOGGER_PSYCOPG,
    fijar_log_de_psycopg,
    url_de_conexion,
)
from oip.persistencia.tablas import metadata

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
        "oip-avisos.container",
        "oip-bot.container",
        "oip-core.network",
        "oip-db-datos.volume",
        "oip-db.container",
        "oip-ingesta.container",
        "oip-migraciones.container",
        "oip-web.container",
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
    # La única mención de todas las interfaces es la de dentro del contenedor (T45, CTR-13).
    texto = (QUADLET / nombre).read_text(encoding="utf-8")
    for variable in ("OIP_WEB_HOST", "OIP_INGESTA_HOST"):  # T45 y T66
        texto = texto.replace(f"{variable}={_TODAS}", "")
    assert _TODAS not in texto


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
    assert '"${config}:/app/config:ro,z"' in texto  # :z compartida, como los Quadlets
    assert '"${config}:/app/config:ro,Z"' not in texto
    assert '--env "OIP_CONFIG=/app/config/oip-config.yaml"' in texto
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
    # Ningún bloque de comandos usa un cliente HTTP (la tabla de trampas sí nombra curl). La
    # §1.12 (T45) sí: sus curl van solo al propio servidor, a la VPN o a la IP pública (C13); y
    # la §1.13 (T61) habla con Telegram (sus destinos los revisa test_t61_despliegue).
    sin_1_12 = texto.split("### 1.12 ")[0] + "## 2. " + texto.split("\n## 2. ", 1)[1]
    bloques = re.findall(r"```bash\n(.*?)```", sin_1_12, re.DOTALL)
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


# --- T29: runbook que se detiene al primer fallo (DEC-299 a DEC-301) y LF (DEC-312) ----------
#
# Los bloques del runbook se corren de verdad con bash y un ``podman`` falso que anota sus
# argumentos y falla en el paso que se le pida: así se comprueba que un bloque se detiene sin
# Podman ni PostgreSQL. Ningún comando sale a la red.

DESDE_EL_CLON = "cd ~/oip-pruebas"


def _texto_runbook() -> str:
    return RUNBOOK.read_text(encoding="utf-8")


def _seccion(titulo: str) -> str:
    texto = _texto_runbook()
    inicio = texto.index(titulo)
    siguiente = re.search(r"^#{2,3} ", texto[inicio + len(titulo) :], re.MULTILINE)
    fin = len(texto) if siguiente is None else inicio + len(titulo) + siguiente.start()
    return texto[inicio:fin]


def _bloques(texto: str) -> list[str]:
    """Bloques ``bash`` sin la sangría de la lista en la que van."""
    return [
        "\n".join(linea[len(sangria) :] for linea in cuerpo.splitlines())
        for sangria, cuerpo in re.findall(r"^( *)```bash\n(.*?)^ *```", texto, re.M | re.S)
    ]


def _bloque_con(seccion: str, marca: str) -> str:
    (bloque,) = [b for b in _bloques(_seccion(seccion)) if marca in b]
    return bloque


def test_gitattributes_fuerza_lf_en_container_y_sh():
    reglas = [
        linea.split()
        for linea in (RAIZ / ".gitattributes").read_text(encoding="utf-8").splitlines()
        if linea.strip() and not linea.startswith("#")
    ]
    assert ["*.container", "text", "eol=lf"] in reglas
    assert ["*.sh", "text", "eol=lf"] in reglas


def test_gitattributes_fuerza_lf_en_network_volume_y_githooks():
    """DEC-315: §1.4 paso 6 copia también ``*.network`` y ``*.volume``, y el hook
    ``.githooks/commit-msg`` no lleva ``.sh``."""
    reglas = [
        linea.split()
        for linea in (RAIZ / ".gitattributes").read_text(encoding="utf-8").splitlines()
        if linea.strip() and not linea.startswith("#")
    ]
    assert ["*.network", "text", "eol=lf"] in reglas
    assert ["*.volume", "text", "eol=lf"] in reglas
    assert [".githooks/*", "text", "eol=lf"] in reglas
    # Cada archivo que §1.4 paso 6 copia tiene su regla.
    paso_6 = _bloque_con("### 1.4", "~/.config/containers/systemd/")
    copiados = re.findall(r"deploy/quadlet/[\w.-]+", paso_6)
    assert {Path(c).suffix for c in copiados} == {".network", ".volume", ".container"}
    assert "file deploy/quadlet/* deploy/*.sh .githooks/*" in paso_6


@pytest.mark.skipif(shutil.which("git") is None, reason="sin git")
def test_git_aplica_eol_lf_a_los_archivos_que_se_copian_a_rocky():
    archivos = [
        "deploy/quadlet/oip-db.container",
        "deploy/quadlet/oip-migraciones.container",
        "deploy/oip-contenedor.sh",
        "scripts/check-egress.sh",
        # DEC-315
        "deploy/quadlet/oip-core.network",
        "deploy/quadlet/oip-db-datos.volume",
        ".githooks/commit-msg",
    ]
    salida = subprocess.run(  # noqa: S603
        ["git", "check-attr", "eol", "--", *archivos],  # noqa: S607
        cwd=RAIZ,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if salida.returncode != 0:
        pytest.skip("no es un clon de git")
    assert salida.stdout.splitlines() == [f"{a}: eol: lf" for a in archivos]
    for archivo in archivos:
        assert b"\r" not in (RAIZ / archivo).read_bytes(), archivo


def test_cada_bloque_del_runbook_empieza_en_el_clon_y_sin_la_plantilla_hostip():
    texto = _texto_runbook()
    bloques = _bloques(texto)
    assert len(bloques) >= 15
    for bloque in bloques:
        assert bloque.splitlines()[0] == DESDE_EL_CLON, bloque
    assert "HostIp" not in texto


def test_el_runbook_dice_rocky_10_2_y_usa_su_python3():
    texto = _texto_runbook()
    assert "Rocky Linux 10.2" in texto
    assert not re.search(r"Rocky(?: Linux)? (?!10\.2)\d", texto)
    assert "python3.12" not in texto  # Rocky 10.2 ya trae 3.12.14 (DEC-301)
    entorno = _bloque_con("### 1.8", "python3 --version")
    assert "sys.version_info < (3, 12)" in entorno
    assert "&& python3 -m venv .venv" in entorno


def test_las_pruebas_de_integracion_usan_un_pgpassfile_temporal_y_no_pgpassword():
    bloque = _bloque_con("### 1.8", "pytest -m integracion")
    assert "PGPASSWORD" not in bloque
    assert 'pgpass="$(mktemp -p "${XDG_RUNTIME_DIR:?}" oip-pgpass.XXXXXX)"' in bloque
    assert "<(podman secret inspect --showsecret" in bloque
    assert 'PGPASSFILE="$pgpass"' in bloque
    lineas = [li.strip() for li in bloque.splitlines()]
    # DEC-316 (B): el borrado es un trap EXIT dentro del subshell, puesto antes de escribir el
    # secreto; ya no hay un rm suelto que se pierda si se corta el pegado.
    assert lineas[1].startswith('( pgpass="$(mktemp')
    trap_en = lineas.index("trap 'rm -f \"$pgpass\"' EXIT")
    escribir_en = next(i for i, li in enumerate(lineas) if li.startswith("sed "))
    assert trap_en < escribir_en
    assert 'rm -f "$pgpass"' not in lineas
    pytest_en = next(i for i, li in enumerate(lineas) if "pytest -m integracion" in li)
    tirar_en = lineas.index("podman exec oip-db dropdb -U oip oip_test")
    assert pytest_en < tirar_en < lineas.index(")")
    # Sin set -e y el dropdb suelto: oip_test se tira aunque pytest falle, y el subshell sale
    # con el código de pytest.
    assert "set -e" not in bloque
    assert not lineas[pytest_en].endswith(("&&", "||", "\\"))
    assert lineas[pytest_en + 1] == "estado=$?"
    assert lineas[lineas.index(")") - 1] == 'exit "$estado"'
    assert re.fullmatch(r'echo "[^"]+: \$\?".*', lineas[lineas.index(")") + 1])


def test_la_frase_del_pgpassfile_dice_que_con_linger_no_se_vacia_al_cerrar_la_sesion():
    """DEC-316 (B): con linger (§1.4 paso 1), ``$XDG_RUNTIME_DIR`` sigue al cerrar la sesión."""
    integracion = " ".join(_seccion("### 1.8").split())
    assert "se vacía al cerrar la sesión)" not in integracion
    assert "Con linger (§1.4 paso 1), `$XDG_RUNTIME_DIR` **no se vacía al cerrar la sesión**" in (
        integracion
    )
    assert "`trap 'rm -f \"$pgpass\"' EXIT`" in integracion


def test_la_etiqueta_de_rollback_lleva_hora_y_no_sobrescribe_una_existente():
    bloque = _bloque_con("### 1.5", ":rollback-")
    assert 't="localhost/oip-core:rollback-$(date +%Y%m%d-%H%M)"' in bloque
    assert bloque.index('if podman image exists "$t"') < bloque.index("podman tag")
    assert "rollback-$(date +%Y%m%d)" not in _texto_runbook()


def test_la_poc_de_migraciones_empieza_en_una_base_vacia_antes_de_migrar_oip():
    instalacion = _seccion("### 1.4")
    assert instalacion.index("PoC de las migraciones en una base vacía (§1.6)") < (
        instalacion.index("Migrar `oip` (§1.5")
    )
    poc = _bloque_con("### 1.6", "upgrade 0001_esquema")
    assert "export OIP_BASE=oip_poc_migraciones" in poc
    assert poc.index("createdb -U oip oip_poc_migraciones") < poc.index("upgrade 0001_esquema")


def test_los_bloques_con_set_e_no_esconden_fallos_en_listas():
    """Con ``set -e``, un comando que falla dentro de ``a && b`` o ``a || b`` no detiene el
    subshell: dentro de esos bloques ningún paso va en una lista."""
    con_set_e = [b for b in _bloques(_texto_runbook()) if "( set -euo pipefail" in b]
    # PoC, carga sintética de §1.7 (DEC-316), prueba de restauración, del respaldo y de
    # configuración, la solicitud de §1.17 (T76) y exportar la configuración de §1.19 (T79).
    assert len(con_set_e) == 7
    for bloque in con_set_e:
        cuerpo = bloque[bloque.index("( set -euo pipefail") : bloque.rindex("\n)")]
        for linea in cuerpo.splitlines():
            codigo = linea.split("#", 1)[0]
            assert "&&" not in codigo and "||" not in codigo, linea
        assert re.search(r'^\)\necho "[^"]+: \$\?"', bloque[bloque.rindex("\n)") + 1 :], re.M)


def test_restaurar_se_detiene_con_return_1_y_registra_pg_restore():
    funcion = _bloque_con("### 1.10", "restaurar() {")
    cuerpo = funcion[funcion.index("restaurar() {") : funcion.index("\n}\n")]
    lineas = [li.strip() for li in cuerpo.splitlines()]
    assert 'podman exec oip-db createdb -U oip "$1" || return 1' in lineas
    assert '-c "SELECT timescaledb_pre_restore()" || return 1' in lineas
    assert 'podman exec -i oip-db pg_restore -U oip -d "$1" < "$2" || estado=$?' in lineas
    assert (
        lineas.index('echo "pg_restore: $estado"')
        == lineas.index('podman exec -i oip-db pg_restore -U oip -d "$1" < "$2" || estado=$?') + 1
    )
    assert lineas[-1] == 'return "$estado"'


def test_la_comparacion_cuenta_cada_tabla_de_metadata():
    funcion = _bloque_con("### 1.10", "restaurar() {")
    (consulta,) = re.findall(r'^V="(.*?)"$', funcion, re.M | re.S)
    contadas = re.findall(r"count\(\*\) FROM (\w+)\) AS (\w+)", consulta)
    # Las de los avisos (T61) valen -1 en una base que todavía no llega a 0007.
    opcionales = re.findall(
        r"to_regclass\('(\w+)'\) IS NULL THEN -1 ELSE \(xpath\('/row/n/text\(\)', query_to_xml"
        r"\('SELECT count\(\*\) AS n FROM (\w+)', false, true, ''\)\)\)\[1\]::text::bigint END\)"
        r" AS (\w+)",
        consulta,
    )
    assert opcionales and all(a == b == c for a, b, c in opcionales)
    assert sorted(a for a, _, _ in opcionales) == sorted(metadata_avisos.tables)
    contadas += [(a, c) for a, _, c in opcionales]
    assert [t for t, _ in contadas] == [a for _, a in contadas]
    # Las de la parte B y las de los avisos (TAB-13 a TAB-19, MIG-0007; T61).
    assert sorted(t for t, _ in contadas) == sorted([*metadata.tables, *metadata_avisos.tables])
    assert len(contadas) == len(set(contadas))
    assert "version_num FROM alembic_version" in consulta and "num_chunks" in consulta
    for b in ("oip_poc oip_restaurada", "oip oip_respaldo"):
        bloque = _bloque_con("### 1.10", f"for b in {b}")
        assert '-Atx -c "$V"' in bloque and "wc -l" in bloque and "diff " in bloque


# --- Bloques corridos con un podman falso ---------------------------------------------------

_PODMAN_FALSO = """#!/bin/sh
printf '%s\\n' "$*" >> "$REGISTRO"
if [ -n "$FALLA" ]; then
    case "$*" in *"$FALLA"*) exit 1 ;; esac
fi
case "$*" in
    *pg_dump*) printf 'volcado' ;;
    *-Atx*) printf 'tabla|1\\n' ;;
esac
exit 0
"""


@pytest.fixture
def shell(tmp_path):
    """Corre un trozo del runbook con bash, un ``podman`` falso y ``HOME`` temporal.

    Devuelve ``(código, salida, llamadas a podman)``."""
    if shutil.which("bash") is None:
        pytest.skip("sin bash")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    podman = bin_dir / "podman"
    podman.write_text(_PODMAN_FALSO, encoding="utf-8")
    podman.chmod(0o755)
    (tmp_path / "oip" / "respaldos").mkdir(parents=True)
    (tmp_path / "run").mkdir(mode=0o700)
    dump = tmp_path / "oip" / "respaldos" / "oip-prueba.dump"
    dump.write_text("volcado", encoding="utf-8")
    registro = tmp_path / "podman.txt"

    def correr(guion: str, falla: str = "") -> tuple[int, str, list[str]]:
        guion = guion.replace(DESDE_EL_CLON, f"cd '{RAIZ}'")
        guion = guion.replace("~/oip/respaldos/ARCHIVO.dump", str(dump))  # DEC-316 (C)
        registro.write_text("", encoding="utf-8")
        entorno = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "HOME": str(tmp_path),
            "XDG_RUNTIME_DIR": str(tmp_path / "run"),
            "REGISTRO": str(registro),
            "FALLA": falla,
        }
        salida = subprocess.run(  # noqa: S603
            ["bash", "-c", guion],  # noqa: S607
            env=entorno,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        llamadas = registro.read_text(encoding="utf-8").splitlines()
        return salida.returncode, salida.stdout + salida.stderr, llamadas

    return correr


def _definiciones() -> str:
    return _bloque_con("### 1.10", "restaurar() {")


def _llamar_restaurar(base: str = "oip_restaurada", archivo: str = "ARCHIVO") -> str:
    return f'{_definiciones()}\nrestaurar {base} ~/oip/respaldos/{archivo}.dump\necho "fin: $?"\n'


def _pasos(llamadas: list[str]) -> list[str]:
    nombres = {
        "createdb": "createdb",
        "timescaledb_pre_restore": "pre_restore",
        "pg_restore --list": "listar",
        "pg_restore -U": "pg_restore",
        "timescaledb_post_restore": "post_restore",
        "dropdb": "dropdb",
        "pg_dump": "pg_dump",
        "-Atx": "comparar",
        " run ": "contenedor",
    }
    pasos = []
    for llamada in llamadas:
        pasos += [n for patron, n in nombres.items() if patron in f" {llamada} "]
    return pasos


def test_restaurar_completa_imprime_pg_restore_0(shell):
    codigo, salida, llamadas = shell(_llamar_restaurar())
    assert codigo == 0
    assert "pg_restore: 0" in salida and "fin: 0" in salida
    assert _pasos(llamadas) == ["createdb", "pre_restore", "pg_restore", "post_restore"]


@pytest.mark.parametrize(
    ("falla", "hechos"),
    [
        ("createdb", ["createdb"]),
        ("timescaledb_pre_restore", ["createdb", "pre_restore"]),
    ],
)
def test_restaurar_se_detiene_si_falla_createdb_o_el_psql_previo(shell, falla, hechos):
    # DEC-300: si createdb falla (la base ya existe, por ejemplo la de producción), no se
    # corre pre_restore ni pg_restore sobre ella.
    codigo, salida, llamadas = shell(_llamar_restaurar(), falla=falla)
    assert codigo == 0  # el shell sigue abierto
    assert "fin: 1" in salida
    assert "pg_restore:" not in salida
    assert _pasos(llamadas) == hechos


def test_restaurar_sin_archivo_no_crea_la_base(shell):
    codigo, salida, llamadas = shell(_llamar_restaurar(archivo="no-existe"))
    assert "fin: 1" in salida and "no existe o está vacío" in salida
    assert llamadas == []


def test_restaurar_con_pg_restore_fallido_lo_imprime_cierra_y_devuelve_el_codigo(shell):
    codigo, salida, llamadas = shell(_llamar_restaurar(), falla="pg_restore -U")
    assert "pg_restore: 1" in salida and "fin: 1" in salida
    assert _pasos(llamadas) == ["createdb", "pre_restore", "pg_restore", "post_restore"]


def test_restaurar_con_set_e_tambien_imprime_pg_restore(shell):
    guion = (
        f"{_definiciones()}\n( set -euo pipefail\n"
        "  restaurar x ~/oip/respaldos/ARCHIVO.dump\n"
        '  echo "no llega"\n)\n'
        'echo "sub: $?"\n'
    )
    codigo, salida, llamadas = shell(guion, falla="pg_restore -U")
    assert "pg_restore: 1" in salida and "sub: 1" in salida and "no llega" not in salida
    assert _pasos(llamadas)[-1] == "post_restore"


def _vuelta_atras_real() -> str:
    bloque = _bloque_con("### 1.10", "dropdb -U oip oip;")
    return f"{_definiciones()}\n{bloque}"


def test_la_vuelta_atras_real_restaura_solo_si_dropdb_termino_bien(shell):
    codigo, salida, llamadas = shell(_vuelta_atras_real())
    assert "restaurar: 0" in salida
    assert _pasos(llamadas) == [
        "listar",
        "dropdb",
        "createdb",
        "pre_restore",
        "pg_restore",
        "post_restore",
    ]


@pytest.mark.parametrize(
    ("falla", "hechos"),
    [("dropdb -U oip oip", ["listar", "dropdb"]), ("pg_restore --list", ["listar"])],
)
def test_la_vuelta_atras_real_no_llama_a_restaurar_si_falla_dropdb_o_el_respaldo(
    shell, falla, hechos
):
    codigo, salida, llamadas = shell(_vuelta_atras_real(), falla=falla)
    assert codigo == 0
    assert "restaurar:" not in salida
    assert _pasos(llamadas) == hechos


def test_la_prueba_de_restauracion_compara_y_borra_solo_si_todo_salio_bien(shell):
    bloque = _bloque_con("### 1.10", "for b in oip_poc oip_restaurada")
    codigo, salida, llamadas = shell(f"{_definiciones()}\n{bloque}")
    assert "prueba de restauración: 0" in salida
    assert _pasos(llamadas) == [
        "pg_dump",
        "createdb",
        "pre_restore",
        "pg_restore",
        "post_restore",
        "comparar",
        "comparar",
        "dropdb",
        "dropdb",
    ]


@pytest.mark.parametrize("falla", ["createdb", "pg_restore -U", "pg_dump"])
def test_la_prueba_de_restauracion_se_detiene_al_primer_fallo(shell, falla):
    bloque = _bloque_con("### 1.10", "for b in oip_poc oip_restaurada")
    codigo, salida, llamadas = shell(f"{_definiciones()}\n{bloque}", falla=falla)
    assert "prueba de restauración: 1" in salida
    assert "comparar" not in _pasos(llamadas) and "dropdb" not in _pasos(llamadas)


def test_la_prueba_de_restauracion_no_deja_su_volcado_en_los_respaldos(shell, tmp_path):
    """DEC-316 (E): el ``*-prueba.dump`` va al directorio temporal y se borra con él."""
    bloque = _bloque_con("### 1.10", "for b in oip_poc oip_restaurada")
    assert "respaldos" not in bloque
    codigo, salida, _ = shell(f"{_definiciones()}\n{bloque}")
    assert "prueba de restauración: 0" in salida
    respaldos = tmp_path / "oip" / "respaldos"
    assert [a.name for a in respaldos.iterdir()] == ["oip-prueba.dump"]  # el del fixture
    assert list((tmp_path / "run").iterdir()) == []


def test_los_bloques_del_runbook_no_llevan_marcadores_entre_angulos():
    """DEC-316 (C): ``<archivo>`` en un comando es una redirección de bash; los marcadores
    van como ``ARCHIVO.dump``. Ningún comando lleva ``<`` pegado a una palabra (``<archivo>``,
    ``<base>``); en los comentarios el texto es libre."""
    for bloque in _bloques(_texto_runbook()):
        for linea in bloque.splitlines():
            codigo = linea.split("#", 1)[0]
            assert not re.search(r"<[^\W\d]", codigo), linea
    vuelta = _seccion("### 1.10")
    assert vuelta.count("f=~/oip/respaldos/ARCHIVO.dump") == 2
    assert "<archivo>" not in _texto_runbook()


def test_la_carga_sintetica_va_en_set_e_y_no_carga_si_oip_poc_ya_existia(shell):
    """DEC-316 (A): si ``createdb oip_poc`` falla, ninguna carga corre en la base existente."""
    bloque = _bloque_con("### 1.7", "oip cargar /datos/b34a.jsonl")
    assert bloque.splitlines()[1] == "( set -euo pipefail"
    codigo, salida, llamadas = shell(bloque, falla="createdb")
    assert "carga sintética: 1" in salida
    assert _pasos(llamadas) == ["createdb"]
    codigo, salida, llamadas = shell(bloque)
    assert "carga sintética: 0" in salida
    corridas = [li for li in llamadas if li.startswith("run ")]
    assert len(corridas) == 4  # upgrade, config cargar y las dos cargas
    url = "OIP_DATABASE_URL=postgresql://oip@oip-db:5432/oip_poc "
    assert all(url in f"{c} " for c in corridas)


def test_la_prueba_del_respaldo_se_detiene_si_restaurar_falla(shell):
    bloque = _bloque_con("### 1.10", "for b in oip oip_respaldo")
    codigo, salida, llamadas = shell(f"{_definiciones()}\n{bloque}", falla="createdb")
    assert "prueba del respaldo: 1" in salida
    assert _pasos(llamadas) == ["createdb"]


def test_la_poc_no_migra_si_la_base_ya_existia(shell):
    bloque = _bloque_con("### 1.6", "upgrade 0001_esquema")
    codigo, salida, llamadas = shell(bloque, falla="createdb")
    assert "PoC: 1" in salida
    assert _pasos(llamadas) == ["createdb"]


def test_la_poc_completa_migra_en_su_base_y_la_borra(shell):
    bloque = _bloque_con("### 1.6", "upgrade 0001_esquema")
    codigo, salida, llamadas = shell(bloque)
    assert "PoC: 0" in salida
    corridas = [li for li in llamadas if li.startswith("run ")]
    assert len(corridas) == 9
    assert all(
        "OIP_DATABASE_URL=postgresql://oip@oip-db:5432/oip_poc_migraciones" in c for c in corridas
    )
    assert _pasos(llamadas)[-1] == "dropdb"


def test_la_prueba_de_configuracion_no_carga_nada_si_la_base_ya_existia(shell, tmp_path):
    bloque = _bloque_con("### 1.10", "oip_config_poc")
    codigo, salida, llamadas = shell(bloque, falla="createdb")
    assert "prueba de la configuración: 1" in salida
    assert _pasos(llamadas) == ["createdb"]
    assert not list((tmp_path / "oip").glob("config-prueba.*"))  # el trap lo borra


# --- DEC-299: la configuración se revierte con el contenido viejo y un version nuevo ----------


def test_design_y_runbook_dicen_que_se_carga_el_contenido_con_un_version_nuevo():
    design = (RAIZ / "openspec/changes/req-2026-0001-b-evaluacion/design.md").read_text(
        encoding="utf-8"
    )
    plan = design[design.index("## Migration Plan") : design.index("## Open Questions")]
    assert "cargando la versión anterior del YAML" not in plan
    assert "con un `version` nuevo" in plan and "DEC-299" in plan and "no la reactiva" in plan
    vuelta = _seccion("### 1.10")
    assert "**su contenido con un `version` nuevo**" in vuelta
    assert "**no la reactiva**" in vuelta
    assert "cargar la versión anterior del YAML con `oip config cargar`" not in vuelta


def test_la_vuelta_atras_de_la_configuracion_del_runbook_funciona_en_memoria(tmp_path):
    """Lo que el runbook pide ver en ``oip_config_poc``, con ``RepositorioMemoria`` y un reloj
    fijo: recargar el YAML viejo no lo reactiva; su contenido con otro ``version`` sí."""
    bloque = _bloque_con("### 1.10", "oip_config_poc")
    sustitucion = re.compile(r'^version: "[^"]*"', re.M)
    assert 'sed \'s/^version: "[^"]*"/version: "2000-01-01.2"/\'' in bloque
    assert 'sed \'s/^version: "[^"]*"/version: "2000-01-01.3"/\'' in bloque
    v1 = (RAIZ / "config" / "oip-config.yaml").read_text(encoding="utf-8")
    textos = {
        "v1.yaml": v1,
        "v2.yaml": sustitucion.sub('version: "2000-01-01.2"', v1, count=1),
        "v1-de-nuevo.yaml": sustitucion.sub('version: "2000-01-01.3"', v1, count=1),
    }
    orden = re.findall(r"^\s*C (\S+)", bloque, re.M)
    assert orden == ["v1.yaml", "v2.yaml", "v1.yaml", "v1-de-nuevo.yaml"]

    repo = RepositorioMemoria()
    inicio = dt.datetime(2026, 12, 1, 8, 0, tzinfo=dt.UTC)
    salidas = []
    activas = []
    for dia, nombre in enumerate(orden):
        instante = inicio + dt.timedelta(days=dia)
        archivo = tmp_path / nombre
        archivo.write_text(textos[nombre], encoding="utf-8")
        salida = io.StringIO()
        codigo = main(
            ["config", "cargar", str(archivo)],
            repositorio=lambda: repo,
            reloj=lambda instante=instante: instante,
            salida=salida,
            errores=io.StringIO(),
        )
        assert codigo == 0
        salidas.append(json.loads(salida.getvalue()))
        activa = repo.version_configuracion_activa(instante)
        assert activa is not None
        activas.append(activa.configuracion)
    assert [s["created"] for s in salidas] == [True, True, False, True]
    assert salidas[2]["loadedAt"] == salidas[0]["loadedAt"]
    assert activas[2].version == "2000-01-01.2"  # recargar v1 no la reactivó
    assert activas[3].version == "2000-01-01.3"
    mismo_version = {"version": activas[0].contenido.version}
    assert activas[3].contenido.model_copy(update=mismo_version) == activas[0].contenido


# --- DEC-301: evidencia de §1.11 que no puede salir vacía ------------------------------------


def test_la_evidencia_de_secretos_cuenta_las_lineas_revisadas():
    bloque = _bloque_con("### 1.11", "-u oip-db -u oip-migraciones")
    lineas = bloque.splitlines()
    assert any("podman history" in li and "| wc -l" in li and "# > 0" in li for li in lineas)
    assert any(
        "journalctl --user -q -u oip-db -u oip-migraciones --no-pager | wc -l" in li
        and "# > 0" in li
        for li in lineas
    )
    assert "journalctl --user -u" not in bloque  # siempre con -q: sin "-- No entries --"
    assert "mayor que 0" in _seccion("### 1.11")
