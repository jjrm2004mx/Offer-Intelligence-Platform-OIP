"""Pruebas independientes de ``oip-tester`` para T23 (CMP-23; RNF-8, RNF-10; DEC-178,
DEC-179, DEC-183, DEC-272; decisión 32 del #34).

T23 no tiene escenarios del REQ (prueba de host, REQ §12). Aquí se comprueba sin Podman ni
PostgreSQL lo que se puede comprobar en este equipo:

- ``deploy/oip-contenedor.sh`` se corre de verdad con un ``podman`` falso que solo anota sus
  argumentos: no publica puertos, monta el secreto donde lo lee la conexión, ``config/`` y
  ``/datos`` en solo lectura y rechaza un nombre de base que no es identificador;
- los Quadlets y el ``Containerfile`` son coherentes entre sí y con la conexión de T06;
- el runbook es ejecutable contra el repo: las revisiones que nombra existen, ``head`` es el
  real, los archivos existen y la carga sintética de §1.7 da lo que dice (``RepositorioMemoria``);
- el runbook nunca muestra la contraseña (``--showsecret`` solo dentro de ``$(...)``/``<(...)``);
- ``0003`` revisa los rechazos antes de tocar nada también al bajar desde ``head``, dentro de
  una sola transacción, y su mensaje no lleva datos;
- ``migrations/env.py`` en un proceso aparte no muestra una contraseña de la URL.

Ninguna prueba sale a la red: el dominio de las URL es ``example.com`` y el ``podman`` es falso.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from oip.cli import main
from oip.persistencia.repositorios import RepositorioMemoria
from oip.persistencia.repositorios.conexion import ARCHIVO_SECRETO, url_de_conexion

RAIZ = Path(__file__).resolve().parent.parent
DEPLOY = RAIZ / "deploy"
QUADLET = DEPLOY / "quadlet"
SCRIPT = DEPLOY / "oip-contenedor.sh"
CONTAINERFILE = DEPLOY / "Containerfile"
CONTAINERIGNORE = RAIZ / ".containerignore"
RUNBOOK = RAIZ / "docs" / "operacion" / "runbook.md"

#: Digest de ``timescale/timescaledb:latest-pg16`` que dio Jesús para Rocky (T23).
DIGEST_DE_JESUS = "sha256:2f190aac33a7ee3913e104082e7ec953d3183b3e228331a11de359b00e413843"
SECRETO = "oip_db_password"
LOCAL = "127.0.0.1"

_hay_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="sin bash")


# --- Utilidades ------------------------------------------------------------------------------


def _quadlet(nombre: str) -> dict[str, list[tuple[str, str]]]:
    """Secciones de un Quadlet: {sección: [(clave, valor), ...]}, en orden."""
    secciones: dict[str, list[tuple[str, str]]] = {}
    actual: str | None = None
    for linea in (QUADLET / nombre).read_text(encoding="utf-8").splitlines():
        texto = linea.strip()
        if not texto or texto.startswith(("#", ";")):
            continue
        if texto.startswith("[") and texto.endswith("]"):
            actual = texto[1:-1]
            secciones.setdefault(actual, [])
            continue
        assert actual is not None
        clave, _, valor = texto.partition("=")
        secciones[actual].append((clave, valor))
    return secciones


def _valores(nombre: str, seccion: str, clave: str) -> list[str]:
    return [v for k, v in _quadlet(nombre).get(seccion, []) if k == clave]


def _uno(nombre: str, seccion: str, clave: str) -> str:
    valores = _valores(nombre, seccion, clave)
    assert len(valores) == 1, f"{nombre} [{seccion}] {clave}: {valores}"
    return valores[0]


def _opciones_de_secreto(valor: str) -> tuple[str, dict[str, str]]:
    nombre, *resto = valor.split(",")
    return nombre, dict(parte.split("=", 1) for parte in resto)


def _runbook() -> str:
    return RUNBOOK.read_text(encoding="utf-8")


def _bloques_bash() -> list[str]:
    return re.findall(r"```bash\n(.*?)```", _runbook(), re.DOTALL)


def _seccion_del_runbook(titulo: str) -> str:
    texto = _runbook()
    inicio = texto.index(titulo)
    siguiente = re.search(r"^#{2,3} ", texto[inicio + len(titulo) :], re.MULTILINE)
    fin = len(texto) if siguiente is None else inicio + len(titulo) + siguiente.start()
    return texto[inicio:fin]


@pytest.fixture
def podman_falso(tmp_path):
    """Un ``podman`` que solo escribe sus argumentos, uno por renglón, en ``argumentos.txt``."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    salida = tmp_path / "argumentos.txt"
    falso = bin_dir / "podman"
    falso.write_text('#!/bin/sh\nprintf \'%s\\n\' "$@" > "$SALIDA_PODMAN"\n', encoding="utf-8")
    falso.chmod(0o755)
    entorno = {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
        "SALIDA_PODMAN": str(salida),
        "HOME": str(tmp_path),
    }
    return entorno, salida


def _correr_script(entorno: dict[str, str], *argumentos: str) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 - script del repo con un podman falso
        ["bash", str(SCRIPT), *argumentos],  # noqa: S607
        env=entorno,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


# --- deploy/oip-contenedor.sh, corrido con un podman falso -----------------------------------


@_hay_bash
def test_el_script_arma_un_podman_run_sin_puertos_con_el_secreto_y_config_en_solo_lectura(
    podman_falso,
):
    entorno, salida = podman_falso
    resultado = _correr_script(entorno, "oip", "config", "cargar", "/app/config/oip-config.yaml")
    assert resultado.returncode == 0, resultado.stderr
    argumentos = salida.read_text(encoding="utf-8").splitlines()
    assert argumentos[0] == "run"
    assert "--rm" in argumentos
    assert "--read-only" in argumentos
    # Ningún puerto publicado (DEC-178) y nada de red del host.
    assert not any(a in ("-p", "--publish", "-P", "--publish-all") for a in argumentos)
    assert not any(a.startswith(("--publish", "--network=host")) for a in argumentos)
    assert argumentos[argumentos.index("--network") + 1] == "oip-core"
    # El secreto se monta exactamente donde lo lee url_de_conexion (T06).
    nombre, opciones = _opciones_de_secreto(argumentos[argumentos.index("--secret") + 1])
    assert nombre == SECRETO
    assert opciones == {"type": "mount", "target": str(ARCHIVO_SECRETO)}
    # config/ del clon en /app/config, solo lectura y con etiqueta SELinux (T-01).
    volumenes = [argumentos[i + 1] for i, a in enumerate(argumentos) if a == "--volume"]
    # :z (compartida) y no :Z: ~/oip/config también lo montan oip-web, oip-ingesta y oip-avisos.
    assert volumenes == [f"{RAIZ / 'config'}:/app/config:ro,z"]
    assert "OIP_CONFIG=/app/config/oip-config.yaml" in argumentos
    # La URL va sin contraseña y la acepta la conexión de T06.
    url = argumentos[argumentos.index("--env") + 1].split("=", 1)[1]
    assert url == "postgresql://oip@oip-db:5432/oip"
    # El comando del operador va al final, tal cual, después de la imagen.
    imagen = argumentos.index("localhost/oip-core:latest")
    assert argumentos[imagen + 1 :] == ["oip", "config", "cargar", "/app/config/oip-config.yaml"]


@_hay_bash
def test_el_script_monta_los_datos_solo_si_se_piden_y_en_solo_lectura(podman_falso, tmp_path):
    entorno, salida = podman_falso
    datos = tmp_path / "datos"
    datos.mkdir()
    entorno = entorno | {"OIP_DATOS_DIR": str(datos), "OIP_BASE": "oip_poc"}
    resultado = _correr_script(entorno, "oip", "cargar", "/datos/b34a.jsonl")
    assert resultado.returncode == 0, resultado.stderr
    argumentos = salida.read_text(encoding="utf-8").splitlines()
    volumenes = [argumentos[i + 1] for i, a in enumerate(argumentos) if a == "--volume"]
    assert f"{datos}:/datos:ro,Z" in volumenes
    assert all(v.endswith((":ro,Z", ":ro,z")) for v in volumenes)
    assert "OIP_DATABASE_URL=postgresql://oip@oip-db:5432/oip_poc" in argumentos


@_hay_bash
@pytest.mark.parametrize(
    "base", ["oip;id", "oip poc", "OIP", "1oip", "oip/../x", "a" * 64, "oip@otro:5432/x"]
)
def test_el_script_rechaza_un_nombre_de_base_que_no_es_identificador(podman_falso, base):
    entorno, salida = podman_falso
    resultado = _correr_script(entorno | {"OIP_BASE": base}, "oip", "--help")
    assert resultado.returncode == 2
    assert not salida.exists(), "no debe llegar a podman"
    # El valor rechazado no se repite en el mensaje.
    assert base not in resultado.stderr.replace("OIP_BASE", "")


@_hay_bash
def test_el_script_sin_comando_no_llama_a_podman(podman_falso):
    entorno, salida = podman_falso
    resultado = _correr_script(entorno)
    assert resultado.returncode == 2
    assert not salida.exists()


def test_el_script_no_toca_la_contrasena():
    texto = SCRIPT.read_text(encoding="utf-8")
    assert "--showsecret" not in texto
    assert "PGPASSWORD" not in texto
    assert "set -x" not in texto
    assert "\r" not in texto  # T-11: LF


# --- Quadlets coherentes entre sí y con la conexión (RNF-8, DEC-178) -------------------------


@pytest.mark.parametrize("nombre", ["oip-db.container", "oip-migraciones.container"])
def test_el_secreto_se_monta_donde_lo_lee_la_conexion_y_lo_puede_leer_un_usuario_sin_root(
    nombre,
):
    """Sin ``uid``/``gid``/``mode``, Podman monta el secreto 0444 (root): lo leen ``postgres``
    en ``oip-db`` y ``oip`` (uid 10001) en ``oip-migraciones``."""
    secreto, opciones = _opciones_de_secreto(_uno(nombre, "Container", "Secret"))
    assert secreto == SECRETO
    assert opciones.get("type") == "mount"
    assert opciones.get("target") == str(ARCHIVO_SECRETO)
    assert set(opciones) <= {"type", "target"}


def test_oip_db_lee_la_contrasena_del_mismo_archivo_que_monta():
    entorno = dict(
        v.split("=", 1) for v in _valores("oip-db.container", "Container", "Environment")
    )
    assert entorno["POSTGRES_PASSWORD_FILE"] == str(ARCHIVO_SECRETO)
    assert "POSTGRES_PASSWORD" not in entorno
    assert entorno["POSTGRES_USER"] == "oip"
    assert entorno["POSTGRES_DB"] == "oip"


def test_oip_db_usa_el_digest_que_dio_jesus_sin_pull():
    assert _uno("oip-db.container", "Container", "Image") == (
        f"docker.io/timescale/timescaledb@{DIGEST_DE_JESUS}"
    )
    assert _uno("oip-db.container", "Container", "Pull") == "never"
    assert DIGEST_DE_JESUS in _runbook()


@pytest.mark.parametrize("nombre", ["oip-db.container", "oip-migraciones.container"])
def test_puertos_publicados_solo_en_127_0_0_1(nombre):
    for valor in _valores(nombre, "Container", "PublishPort"):
        assert valor.startswith(f"{LOCAL}:"), valor
        assert valor.count(":") == 2, valor
    assert _valores(nombre, "Container", "Network") == ["oip-core.network"]


def test_la_red_y_el_volumen_que_usan_los_contenedores_existen_con_ese_nombre():
    assert _uno("oip-core.network", "Network", "NetworkName") == "oip-core"
    assert _uno("oip-db-datos.volume", "Volume", "VolumeName") == "oip-db-datos"
    volumen = _uno("oip-db.container", "Container", "Volume")
    assert volumen == "oip-db-datos.volume:/var/lib/postgresql/data"
    # El script efímero usa la misma red por nombre.
    assert "--network oip-core" in SCRIPT.read_text(encoding="utf-8")


def test_las_migraciones_corren_una_vez_despues_de_oip_db_y_no_al_arrancar_el_host():
    nombre = "oip-migraciones.container"
    secciones = _quadlet(nombre)
    assert "Install" not in secciones, "sin [Install]: no migra sola sin respaldo (DEC-179)"
    # Decisión de Jesús en T23-1 (#34): Wants= y ningún Requires=, para que `restart oip-db`
    # no reinicie esta unidad ni corra `upgrade head` sin el respaldo de §1.5.
    assert _valores(nombre, "Unit", "Wants") == ["oip-db.service"]
    for clave in ("Requires", "BindsTo", "PartOf", "Requisite"):
        assert _valores(nombre, "Unit", clave) == [], clave
    assert _valores(nombre, "Unit", "After") == ["oip-db.service"]
    assert _uno(nombre, "Service", "Type") == "oneshot"
    assert _uno(nombre, "Container", "Image") == "localhost/oip-core:latest"
    assert _uno(nombre, "Container", "Pull") == "never"
    assert _uno(nombre, "Container", "Exec") == "alembic -c /app/alembic.ini upgrade head"
    assert _valores(nombre, "Container", "PublishPort") == []


def test_la_espera_de_las_migraciones_va_por_tcp_y_escapa_el_dolar_para_systemd():
    """En una unidad de systemd ``$`` se expande; ``$$`` llega a ``sh`` como ``$``."""
    previo = _uno("oip-migraciones.container", "Service", "ExecStartPre")
    assert previo.startswith("/bin/sh -c '") and previo.endswith("'")
    assert "/usr/bin/podman exec oip-db pg_isready" in previo
    assert f"-h {LOCAL}" in previo
    assert re.search(r"(?<!\$)\$(?!\$)", previo) is None, "un $ sin escapar"
    assert "%" not in previo  # sin especificadores de systemd
    assert "exit 1" in previo  # falla si la base no responde


def test_la_url_de_las_migraciones_y_del_script_toma_la_contrasena_del_archivo(tmp_path):
    clave = "clave-sintetica-" + "t23"
    archivo = tmp_path / "oip_db_password"
    archivo.write_text(clave + "\n", encoding="utf-8")
    del_quadlet = dict(
        v.split("=", 1) for v in _valores("oip-migraciones.container", "Container", "Environment")
    )["OIP_DATABASE_URL"]
    for texto in (del_quadlet, "postgresql://oip@oip-db:5432/oip_poc"):
        url = url_de_conexion({"OIP_DATABASE_URL": texto}, archivo)
        assert url.password == clave
        assert url.drivername == "postgresql+psycopg"
        assert clave not in str(url)
        assert clave not in repr(url)


# --- Containerfile y .containerignore (RNF-8, RNF-10) ----------------------------------------


def _instrucciones() -> list[tuple[str, str]]:
    texto = CONTAINERFILE.read_text(encoding="utf-8").replace("\\\n", " ")
    instrucciones = []
    for linea in texto.splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#"):
            orden, _, resto = linea.partition(" ")
            instrucciones.append((orden.upper(), resto.strip()))
    return instrucciones


def _ignorado(ruta: str) -> bool:
    patrones = [
        p.strip()
        for p in CONTAINERIGNORE.read_text(encoding="utf-8").splitlines()
        if p.strip() and not p.startswith("#")
    ]
    return any(fnmatch(ruta, p) or fnmatch(ruta.split("/")[0], p) for p in patrones)


def test_containerfile_python_3_12_como_pide_pyproject():
    desde = [r for o, r in _instrucciones() if o == "FROM"]
    assert desde == ["docker.io/library/python:3.12-slim"]
    pyproject = (RAIZ / "pyproject.toml").read_text(encoding="utf-8")
    assert 'requires-python = ">=3.12"' in pyproject


def test_containerfile_termina_como_usuario_sin_privilegios_y_con_uid_fijo():
    instrucciones = _instrucciones()
    usuarios = [r for o, r in instrucciones if o == "USER"]
    assert usuarios == ["oip"]
    ultimo_user = max(i for i, (o, _) in enumerate(instrucciones) if o == "USER")
    assert all(o not in ("RUN", "COPY", "ADD") for o, _ in instrucciones[ultimo_user + 1 :])
    crear = next(r for o, r in instrucciones if o == "RUN" and "useradd" in r)
    assert "--uid 10001" in crear
    assert "--shell /usr/sbin/nologin" in crear


def test_containerfile_sin_add_ni_secretos_en_env_arg_o_run():
    for orden, resto in _instrucciones():
        assert orden != "ADD", "ADD puede bajar de la red o desempacar: se usa COPY"
        assert orden != "ARG"
        if orden in ("ENV", "RUN", "LABEL"):
            assert not re.search(r"pass|secret|token|PGPASS|--mount=type=secret", resto, re.I)
            assert "/run/secrets" not in resto


def test_cada_copy_del_containerfile_existe_y_no_lo_excluye_el_containerignore():
    fuentes = []
    for orden, resto in _instrucciones():
        if orden == "COPY":
            *origen, _destino = resto.split()
            fuentes.extend(origen)
    assert set(fuentes) == {"pyproject.toml", "README.md", "src", "alembic.ini", "migrations"}
    for fuente in fuentes:
        assert (RAIZ / fuente).exists(), fuente
        assert not _ignorado(fuente), fuente


@pytest.mark.parametrize(
    "ruta", [".git", ".venv", "config", ".env", ".env.local", "tests", "docs", "x.dump", "k.pem"]
)
def test_containerignore_deja_fuera_lo_que_no_va_en_la_imagen(ruta):
    assert _ignorado(ruta)


def test_alembic_ini_encuentra_las_migraciones_junto_a_el_dentro_de_la_imagen():
    texto = (RAIZ / "alembic.ini").read_text(encoding="utf-8")
    assert re.search(r"^script_location\s*=\s*%\(here\)s/migrations\s*$", texto, re.MULTILINE)
    assert re.search(r"^sqlalchemy\.url", texto, re.MULTILINE) is None


# --- Runbook ejecutable contra el repo (DEC-179, DEC-183) ------------------------------------


def test_las_revisiones_del_runbook_existen_y_head_es_el_real():
    script = ScriptDirectory.from_config(Config(str(RAIZ / "alembic.ini")))
    existentes = {r.revision for r in script.walk_revisions()}
    nombradas = set(re.findall(r"\b(000\d_[a-z0-9_]+)\b", _runbook()))
    assert nombradas, "el runbook nombra revisiones"
    assert nombradas <= existentes, nombradas - existentes
    (head,) = script.get_heads()
    for revision in re.findall(r"\b(000\d_[a-z0-9_]+) \(head\)", _runbook()):
        assert revision == head


def test_los_archivos_que_usa_el_runbook_existen_en_el_repo():
    texto = _runbook()
    assert "/app/config/oip-config.yaml" in texto
    assert (RAIZ / "config" / "oip-config.yaml").is_file()
    # solicitud.jsonl lo escribe el propio bloque de §1.17 en un directorio temporal (T76).
    assert '> "$d/solicitud.jsonl"' in texto
    for archivo in set(re.findall(r"/datos/([\w.]+)", texto)) - {"solicitud.jsonl"}:
        assert (RAIZ / "tests" / "fixtures" / "archivos" / archivo).is_file(), archivo
    for relativo in re.findall(r"deploy/[\w./-]+", texto):
        assert (RAIZ / relativo.rstrip(".")).exists(), relativo


def test_la_carga_sintetica_del_runbook_da_lo_que_dice_el_runbook():
    """§1.7, reproducido con ``RepositorioMemoria`` en el orden del runbook: lo que Jesús
    tiene que ver en Rocky (23.2) es esto mismo."""
    seccion = _seccion_del_runbook("### 1.7")
    repositorio = RepositorioMemoria()

    def correr(*argv: str) -> dict:
        salida, errores = io.StringIO(), io.StringIO()
        codigo = main(list(argv), repositorio=lambda: repositorio, salida=salida, errores=errores)
        assert codigo == 0, errores.getvalue()
        return json.loads(salida.getvalue())

    config = str(RAIZ / "config" / "oip-config.yaml")
    assert correr("config", "cargar", config)["created"] is True
    assert correr("config", "cargar", config)["created"] is False
    assert '"created": true' in seccion and "`false` si se repite" in seccion

    archivos = RAIZ / "tests" / "fixtures" / "archivos"
    a = correr("cargar", str(archivos / "b34a.jsonl"))
    assert (a["loaded"], a["rejected"]) == (2, 2)
    assert "`loaded: 2`, `rejected: 2`" in seccion
    assert {(r["line"], r["reason"]) for r in a["rejections"]} == {
        (2, "CAMPO OBLIGATORIO FALTANTE (exchangeRate)"),
        (4, "TIPO DE REGISTRO DESCONOCIDO"),
    }
    assert "`CAMPO OBLIGATORIO FALTANTE (exchangeRate)` en el renglón 2" in seccion
    assert "`TIPO DE REGISTRO DESCONOCIDO`\nen el 4" in seccion

    b = correr("cargar", str(archivos / "local_comparable__b34b.csv"))
    assert (b["loaded"], b["rejected"]) == (3, 1)
    assert [(r["line"], r["reason"]) for r in b["rejections"]] == [
        (5, "CAMPO OBLIGATORIO FALTANTE (condition)")
    ]
    assert "`loaded: 3`, `rejected: 1`" in seccion
    assert "`CAMPO OBLIGATORIO FALTANTE (condition)` en el renglón 5" in seccion


def test_config_cargar_del_runbook_sin_instante_sale_con_0_al_repetir_aunque_cambie_el_reloj():
    """Interacción con T28 (DEC-288 b): el runbook corre ``oip config cargar`` sin
    ``--instante``, así que repetirlo con otro reloj sale con 0, sin aviso, y ``loadedAt`` es
    el de la primera carga. La salida 1 de DEC-288 b solo aplica con ``--instante``, que el
    runbook no usa."""
    texto = _runbook()
    comandos = [b for b in _bloques_bash() for linea in b.splitlines() if "config cargar" in linea]
    assert comandos, "el runbook ya no corre oip config cargar"
    assert not re.search(r"config cargar[^\n]*--instante", texto)

    repositorio = RepositorioMemoria()
    config = str(RAIZ / "config" / "oip-config.yaml")
    primero = dt.datetime(2026, 12, 1, 8, 0, tzinfo=dt.UTC)
    resultados = []
    for instante in (primero, primero + dt.timedelta(days=3)):
        salida, errores = io.StringIO(), io.StringIO()
        codigo = main(
            ["config", "cargar", config],
            repositorio=lambda: repositorio,
            reloj=lambda instante=instante: instante,
            salida=salida,
            errores=errores,
        )
        assert codigo == 0
        assert errores.getvalue() == ""
        resultados.append(json.loads(salida.getvalue()))
    assert [r["created"] for r in resultados] == [True, False]
    assert {r["loadedAt"] for r in resultados} == {"2026-12-01T08:00:00+00:00"}


def test_las_cargas_y_las_pruebas_del_runbook_van_a_bases_desechables():
    carga = _seccion_del_runbook("### 1.7")
    for linea in carga.splitlines():
        if "oip-contenedor.sh" in linea and "OIP_BASE=" in linea:
            assert "OIP_BASE=oip_poc" in linea, linea
    integracion = _seccion_del_runbook("### 1.8")
    urls = re.findall(r"OIP_TEST_DATABASE_URL='([^']+)'", integracion)
    assert urls and all(u.endswith("/oip_test") for u in urls)
    assert all("@" in u and ":" not in u.split("@")[0].split("//")[1] for u in urls)


def test_la_carga_sintetica_corre_entera_dentro_de_un_subshell_con_set_e():
    """DEC-316 (A): los cinco pasos de §1.7 van dentro de ``( set -euo pipefail ... )`` y
    cada uno sigue apuntando a ``oip_poc``."""
    (bloque,) = re.findall(r"```bash\n(.*?)```", _seccion_del_runbook("### 1.7"), re.DOTALL)
    lineas = bloque.splitlines()
    assert lineas[:2] == ["cd ~/oip-pruebas", "( set -euo pipefail"]
    cierre = lineas.index(")")
    assert re.fullmatch(r'echo "carga sintética: \$\?".*', lineas[cierre + 1])
    dentro = lineas[2:cierre]
    assert "  podman exec oip-db createdb -U oip oip_poc" in dentro
    assert sum("OIP_BASE=oip_poc " in li for li in dentro) == 4
    assert not [li for li in lineas[cierre + 1 :] if "oip-contenedor.sh" in li or "podman" in li]


def test_el_runbook_nunca_muestra_la_contrasena():
    """``--showsecret`` solo dentro de una sustitución (``$(...)`` o ``<(...)``): el historial
    del shell guarda el comando, no el valor. Nunca ``echo``/``printf``/``cat`` del secreto."""
    for bloque in _bloques_bash():
        for linea in bloque.splitlines():
            if "--showsecret" in linea:
                assert re.search(r"[$<]\(podman secret inspect --showsecret", linea), linea
                assert not re.search(r"\b(echo|printf|cat|tee)\b", linea), linea
            assert not re.search(r"PGPASSWORD=(?![\"']?\$\()", linea), linea
            assert "set -x" not in linea
            assert not re.search(r"postgres(?:ql)?(?:\+psycopg)?://[^@\s/]+:[^@\s/]+@", linea)
    # La creación del secreto va por tubería, sin archivo intermedio.
    assert "openssl rand -hex 32 | tr -d '\\n' | podman secret create oip_db_password -" in (
        _runbook()
    )


def test_el_runbook_cubre_respaldo_rollback_volumenes_poc_y_notas():
    texto = _runbook()
    assert "pg_dump -Fc" in texto
    # DEC-301 (T29): la etiqueta lleva fecha y hora, :rollback-%Y%m%d-%H%M.
    assert 'localhost/oip-core:rollback-$(date +%Y%m%d-%H%M)"' in texto
    volumenes = _seccion_del_runbook("### 1.2")
    assert "`oip-db-datos`" in volumenes and "nunca" in volumenes
    poc = _seccion_del_runbook("### 1.6")
    orden = [
        poc.index(p)
        for p in (
            "upgrade 0001_esquema",
            "upgrade 0002_hypertables",
            "downgrade 0001_esquema",
            "upgrade head",
        )
    ]
    assert orden == sorted(orden)
    assert "timescaledb_information.hypertables" in poc
    notas = _seccion_del_runbook("### 1.9")
    assert "DEBUG" in notas and "`0003`" in notas and "pg_isready -h 127.0.0.1" in notas
    integracion = _seccion_del_runbook("### 1.8")
    assert "pytest -m integracion -rxX" in integracion


def test_la_vuelta_atras_restaura_con_el_procedimiento_de_timescaledb():
    vuelta = _seccion_del_runbook("### 1.10")
    restaurar = vuelta.index("pg_restore")
    assert "timescaledb_pre_restore()" in vuelta[:restaurar]
    assert "timescaledb_post_restore()" in vuelta[restaurar:]


# --- 0003: la guarda, desde head y en una sola transacción (DEC-272) -------------------------


def test_bajar_desde_head_revisa_los_rechazos_antes_de_tocar_0003_en_una_sola_transaccion():
    salida = io.StringIO()
    config = Config(str(RAIZ / "alembic.ini"), output_buffer=salida)
    command.downgrade(config, "head:0002_hypertables", sql=True)
    sql = salida.getvalue()
    assert sql.count("BEGIN;") == 1
    assert sql.rstrip().endswith("COMMIT;")
    guarda = sql.index("WHERE result = 'RECHAZADA_VALIDACION'")
    # Todo lo de 0003 va después de la guarda (lo de 0005 y 0004 se revierte con ROLLBACK).
    tramo_0003 = sql[sql.index("-- Running downgrade 0003_registro_de_rechazo") :]
    assert tramo_0003.index("WHERE result = 'RECHAZADA_VALIDACION'") < tramo_0003.index("DROP ")
    assert guarda > sql.index("-- Running downgrade 0003_registro_de_rechazo")
    mensaje = re.search(r"RAISE EXCEPTION\s+'([^']*)'", tramo_0003)
    assert mensaje is not None
    assert mensaje.group(1) == (
        "0003_registro_de_rechazo solo se revierte sin rechazos guardados: restaure el respaldo"
    )
    assert "%" not in mensaje.group(1)  # sin datos interpolados


# --- migrations/env.py en un proceso aparte (RNF-8) ------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        # Armada por partes para que el escaneo de credenciales del repo (T05) no la tome.
        "postgresql://" + "oip:" + "{clave}@db.example.com:5432/oip",
        "postgresql://oip@db.example.com:5432/oip?password={clave}",
        "postgresql://oip@db.example.com:5432/oip?PassFile={clave}",
    ],
)
def test_alembic_en_otro_proceso_no_muestra_la_contrasena_de_la_url(tmp_path, url):
    clave = "ClaveSintetica" + "T23tester"
    entorno = {k: v for k, v in os.environ.items() if not k.startswith(("OIP_", "PG"))}
    entorno["OIP_DATABASE_URL"] = url.format(clave=clave)
    resultado = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", "-c", str(RAIZ / "alembic.ini"), "upgrade", "head"],
        cwd=tmp_path,
        env=entorno,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert resultado.returncode != 0
    assert "no debe llevar la contraseña" in resultado.stderr
    assert clave not in resultado.stderr + resultado.stdout
    assert "db.example.com" not in resultado.stderr + resultado.stdout


def test_alembic_sin_url_falla_con_el_mensaje_de_siempre(tmp_path):
    entorno = {k: v for k, v in os.environ.items() if not k.startswith(("OIP_", "PG"))}
    resultado = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", "-c", str(RAIZ / "alembic.ini"), "current"],
        cwd=tmp_path,
        env=entorno,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert resultado.returncode != 0
    assert "falta la variable de entorno OIP_DATABASE_URL" in resultado.stderr


# --- Pasada 2: el procedimiento de restauración de §1.10, paso por paso (T23-D1) -------------


def _funcion_restaurar() -> list[str]:
    vuelta = _seccion_del_runbook("### 1.10")
    cuerpo = re.search(r"restaurar\(\) \{[^\n]*\n(.*?)\n\s*\}\n", vuelta, re.DOTALL)
    assert cuerpo is not None, "falta la función restaurar"
    return [linea.strip() for linea in cuerpo.group(1).splitlines() if linea.strip()]


def test_restaurar_crea_la_extension_en_la_destino_antes_de_pre_restore_y_luego_post_restore():
    texto = "\n".join(_funcion_restaurar())
    pasos = [
        'podman exec oip-db createdb -U oip "$1"',
        '-c "CREATE EXTENSION IF NOT EXISTS timescaledb"',
        '-c "SELECT timescaledb_pre_restore()"',
        'podman exec -i oip-db pg_restore -U oip -d "$1" < "$2"',
        '-c "SELECT timescaledb_post_restore()"',
    ]
    posiciones = [texto.index(p) for p in pasos]
    assert posiciones == sorted(posiciones)
    # La extensión y pre_restore se piden en la base destino ($1), con ON_ERROR_STOP.
    previo = texto[: posiciones[3]]
    psql = previo[previo.index("psql") :]
    assert psql.startswith('psql -U oip -d "$1" -v ON_ERROR_STOP=1')
    assert texto[posiciones[3] :].count('-d "$1"') == 2
    assert "PGPASSWORD" not in texto and "--showsecret" not in texto
    assert "-h " not in texto  # por el socket dentro de oip-db: sin contraseña


def test_la_prueba_de_restauracion_compara_lo_que_rompe_una_restauracion_incompleta():
    vuelta = _seccion_del_runbook("### 1.10")
    consulta = re.search(r'V="(.*?)"\n', vuelta, re.DOTALL)
    assert consulta is not None
    v = consulta.group(1)
    for parte in (
        "version_num FROM alembic_version",
        "num_chunks",
        "timescaledb_information.hypertables",
        "count(*) FROM price_observation",
        "count(*) FROM availability_observation",
        "count(*) FROM amazon_listing_observation",
        "count(*) FROM load_run",
        "count(*) FROM evaluation",
    ):
        assert parte in v, parte
    assert "for b in oip_poc oip_restaurada" in vuelta
    restaurar = vuelta.index("restaurar oip_restaurada")
    comparar = vuelta.index("for b in oip_poc oip_restaurada")
    borrar = vuelta.index("dropdb -U oip oip_restaurada")
    assert vuelta.index("pg_dump -Fc -U oip -d oip_poc") < restaurar < comparar < borrar
    assert comparar < vuelta.index("dropdb -U oip oip_poc")
    # §1.7 ya no borra oip_poc antes de la prueba.
    assert "dropdb -U oip oip_poc" not in _seccion_del_runbook("### 1.7")
