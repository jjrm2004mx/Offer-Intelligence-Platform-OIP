"""Pruebas independientes de ``oip-tester`` para T29 (DEC-299 a DEC-302, DEC-312; CMP-23,
RNF-8, RNF-10).

T29 no tiene escenarios del REQ (prueba de host: la corre Jesús en Rocky, casilla 29.2). Aquí
se corren de verdad, con bash y comandos falsos (``podman``, ``journalctl`` y ``pytest``), los
bloques del runbook que las pruebas del developer no ejecutan:

- §1.8: el ``PGPASSFILE`` temporal es 0600, tiene la línea que lee libpq, el secreto nunca va
  en los argumentos de un proceso ni en el entorno, y el archivo no queda en disco aunque
  ``pytest`` falle o falte ``XDG_RUNTIME_DIR``;
- §1.5: la etiqueta ``:rollback-`` con hora no se sobrescribe, y un ``pg_dump`` que falla o
  queda vacío no deja un respaldo;
- §1.10: una diferencia en la comparación detiene la prueba sin borrar las bases;
- §1.11: un journal vacío da ``0`` líneas (la evidencia queda pendiente) y el ``grep`` del
  secreto sí cuenta una aparición;
- la configuración del repo con los ``sed`` de §1.10 cambia solo el ``version`` (DEC-299);
- ``.gitattributes`` deja LF en un checkout con ``core.autocrlf=true`` (DEC-312);
- ``oip-migraciones`` sigue con ``Wants=`` + ``After=`` hacia ``oip-db`` (DEC-302).

T33 (DEC-315, DEC-316): el ``trap`` de §1.8 borra el archivo aunque el subshell muera por una
señal, el volcado de la prueba de restauración no queda en ``~/oip/respaldos/``, los marcadores
son ``ARCHIVO.dump`` y ``.gitattributes`` cubre también ``*.network``, ``*.volume`` y
``.githooks/*``.

Ninguna prueba sale a la red, usa Podman ni lee un secreto real: el secreto es sintético.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

from oip.configuracion import cargar_configuracion_texto

RAIZ = Path(__file__).resolve().parent.parent
RUNBOOK = RAIZ / "docs" / "operacion" / "runbook.md"
DESDE_EL_CLON = "cd ~/oip-pruebas"
SECRETO = "s3cr3t0sintetic0deprueba0123456789abcdef"  # sintético; no es la contraseña real

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="sin bash")


def _texto() -> str:
    return RUNBOOK.read_text(encoding="utf-8")


def _seccion(titulo: str) -> str:
    texto = _texto()
    inicio = texto.index(titulo)
    resto = texto[inicio + len(titulo) :]
    siguiente = re.search(r"^#{2,3} ", resto, re.MULTILINE)
    return texto[
        inicio : len(texto) if siguiente is None else inicio + len(titulo) + siguiente.start()
    ]


def _bloque(seccion: str, marca: str) -> str:
    bloques = [
        "\n".join(linea[len(sangria) :] for linea in cuerpo.splitlines())
        for sangria, cuerpo in re.findall(
            r"^( *)```bash\n(.*?)^ *```", _seccion(seccion), re.M | re.S
        )
    ]
    (bloque,) = [b for b in bloques if marca in b]
    assert bloque.splitlines()[0] == DESDE_EL_CLON
    return bloque


# Podman falso: anota sus argumentos (uno por renglón) y responde lo mínimo.
#   FALLA: subcadena de los argumentos que hace fallar la llamada.
#   EXISTE: imágenes (separadas por espacios) para las que ``image exists`` da 0.
#   VACIO=1: pg_dump no escribe nada. DISTINTA: base cuya comparación da otro valor.
_PODMAN = r"""#!/bin/sh
printf '%s\n' "$*" >> "$REGISTRO"
if [ -n "$FALLA" ]; then
    case "$*" in *"$FALLA"*) exit 1 ;; esac
fi
case "$*" in
    "image exists "*)
        for i in $EXISTE; do [ "$3" = "$i" ] && exit 0; done
        exit 1 ;;
    *"secret inspect --showsecret"*) printf '%s' "$SECRETO_FALSO" ;;
    *pg_dump*) [ "$VACIO" = 1 ] || printf 'volcado' ;;
    *"pg_restore --list"*) cat > /dev/null || exit 1 ;;
    *"alembic -c /app/alembic.ini current"*) printf '0005_tab12_por_observacion (head)\n' ;;
    *-Atx*)
        case "$*" in *"-d $DISTINTA "*) printf 'tabla|2\n' ;; *) printf 'tabla|1\n' ;; esac ;;
    "history "*) printf 'RUN pip install .\nUSER oip\n' ;;
esac
exit 0
"""

# pytest falso de §1.8: comprueba el PGPASSFILE sin copiar el secreto a ningún lado.
_PYTEST = r"""#!/bin/sh
{
  printf 'argv=%s\n' "$*"
  printf 'pgpassword=%s\n' "${PGPASSWORD-ausente}"
  if env | grep -v '^SECRETO_FALSO=' | grep -qF "$SECRETO_FALSO"; then
    echo "entorno=CON SECRETO"
  else
    echo "entorno=limpio"
  fi
  if [ -n "$PGPASSFILE" ] && [ -f "$PGPASSFILE" ]; then
    printf 'permisos=%s\n' "$(stat -c '%a' "$PGPASSFILE")"
    if [ "$(cat "$PGPASSFILE")" = "127.0.0.1:5432:oip_test:oip:$SECRETO_FALSO" ]; then
      echo "contenido=ok"
    else
      echo "contenido=otro"
    fi
  else
    echo "pgpassfile=no existe"
  fi
} >> "$REGISTRO_PYTEST"
# MATAR: señal que el pytest falso manda al subshell del runbook (un corte a la mitad).
if [ -n "$MATAR" ]; then
    kill -"$MATAR" "$PPID"
    sleep 1
fi
exit "${CODIGO_PYTEST:-0}"
"""

_JOURNALCTL = r"""#!/bin/sh
printf '%s\n' "$*" >> "$REGISTRO"
[ -n "$JOURNAL" ] && printf '%s\n' "$JOURNAL"
exit 0
"""


@pytest.fixture
def host(tmp_path):
    """Un host falso: ``HOME`` y ``XDG_RUNTIME_DIR`` temporales, ``podman``, ``journalctl`` y
    un clon con ``.venv/bin/pytest`` falsos. Devuelve una función que corre un bloque."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for nombre, guion in (("podman", _PODMAN), ("journalctl", _JOURNALCTL)):
        (bin_dir / nombre).write_text(guion, encoding="utf-8")
        (bin_dir / nombre).chmod(0o755)
    clon = tmp_path / "clon"
    (clon / ".venv" / "bin").mkdir(parents=True)
    (clon / ".venv" / "bin" / "pytest").write_text(_PYTEST, encoding="utf-8")
    (clon / ".venv" / "bin" / "pytest").chmod(0o755)
    (tmp_path / "oip" / "respaldos").mkdir(parents=True)
    (tmp_path / "run").mkdir(mode=0o700)
    registro = tmp_path / "podman.txt"
    registro_pytest = tmp_path / "pytest.txt"

    def correr(bloque: str, *, en_el_repo: bool = False, sin_xdg: bool = False, **extra: str):
        destino = RAIZ if en_el_repo else clon
        guion = bloque.replace(DESDE_EL_CLON, f"cd '{destino}'")
        registro.write_text("", encoding="utf-8")
        registro_pytest.write_text("", encoding="utf-8")
        entorno = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "HOME": str(tmp_path),
            "XDG_RUNTIME_DIR": str(tmp_path / "run"),
            "REGISTRO": str(registro),
            "REGISTRO_PYTEST": str(registro_pytest),
            "SECRETO_FALSO": SECRETO,
            "LC_ALL": "C",
            **extra,
        }
        if sin_xdg:
            del entorno["XDG_RUNTIME_DIR"]
        salida = subprocess.run(  # noqa: S603
            ["bash", "-c", guion],  # noqa: S607
            env=entorno,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return (
            salida.returncode,
            salida.stdout + salida.stderr,
            registro.read_text(encoding="utf-8").splitlines(),
            registro_pytest.read_text(encoding="utf-8").splitlines(),
        )

    return correr


def _archivos_con_el_secreto(raiz: Path) -> list[Path]:
    encontrados = []
    for ruta in raiz.rglob("*"):
        if ruta.is_file() and SECRETO.encode() in ruta.read_bytes():
            encontrados.append(ruta)
    return encontrados


# --- §1.8: PGPASSFILE temporal (DEC-301; RNF-8) ----------------------------------------------


@pytest.mark.parametrize("codigo_pytest", ["0", "1"])
def test_el_pgpassfile_es_0600_lo_lee_pytest_y_se_borra_aunque_pytest_falle(
    host, tmp_path, codigo_pytest
):
    bloque = _bloque("### 1.8", "pytest -m integracion")
    codigo, salida, llamadas, visto = host(bloque, CODIGO_PYTEST=codigo_pytest)
    assert "600" in salida.splitlines()  # el stat del runbook
    assert "permisos=600" in visto and "contenido=ok" in visto
    assert "pgpassword=ausente" in visto and "entorno=limpio" in visto
    # El secreto nunca fue argumento de un proceso (lo que se vería en ps o en el historial).
    assert not [li for li in llamadas + visto if SECRETO in li]
    assert SECRETO not in salida
    # Al terminar no queda en disco: ni en XDG_RUNTIME_DIR ni en ningún otro lado.
    assert list((tmp_path / "run").iterdir()) == []
    assert _archivos_con_el_secreto(tmp_path) == []
    # oip_test se tira aunque pytest falle.
    assert llamadas[-1] == "exec oip-db dropdb -U oip oip_test"
    # DEC-316 (B): el subshell sale con el código de pytest.
    assert f"pruebas de integración: {codigo_pytest}" in salida


def test_el_pgpassfile_se_borra_aunque_el_subshell_muera_por_una_senal(host, tmp_path):
    """DEC-316 (B): el ``trap ... EXIT`` corre también si el subshell termina por una señal a
    la mitad de ``pytest`` (el ``rm`` suelto de antes no corría)."""
    bloque = _bloque("### 1.8", "pytest -m integracion")
    _, salida, llamadas, visto = host(bloque, MATAR="TERM")
    assert "contenido=ok" in visto  # el archivo existía mientras corría pytest
    assert "pruebas de integración: 143" in salida  # 128 + SIGTERM
    assert list((tmp_path / "run").iterdir()) == []
    assert _archivos_con_el_secreto(tmp_path) == []
    assert SECRETO not in salida


def test_sin_xdg_runtime_dir_el_secreto_no_se_escribe_en_ningun_lado(host, tmp_path):
    bloque = _bloque("### 1.8", "pytest -m integracion")
    _, salida, llamadas, visto = host(bloque, sin_xdg=True)
    assert "XDG_RUNTIME_DIR" in salida  # el ${XDG_RUNTIME_DIR:?} avisa
    assert _archivos_con_el_secreto(tmp_path) == []
    assert SECRETO not in salida
    assert "pgpassfile=no existe" in visto


# --- §1.5: etiqueta de vuelta atrás y respaldo (DEC-301, DEC-179) -----------------------------


def test_la_etiqueta_de_rollback_nueva_lleva_fecha_y_hora(host):
    bloque = _bloque("### 1.5", ":rollback-")
    codigo, _, llamadas, _ = host(bloque, EXISTE="localhost/oip-core:latest")
    assert codigo == 0
    (tag,) = [li for li in llamadas if li.startswith("tag ")]
    assert re.fullmatch(
        r"tag localhost/oip-core:latest localhost/oip-core:rollback-\d{8}-\d{4}", tag
    )


def test_la_etiqueta_de_rollback_existente_no_se_sobrescribe(host):
    bloque = _bloque("### 1.5", ":rollback-")
    # El podman falso da "existe" a la etiqueta de este minuto: se calcula igual que el bloque.
    bloque_fijo = bloque.replace("$(date +%Y%m%d-%H%M)", "20261204-0101")
    existe = "localhost/oip-core:latest localhost/oip-core:rollback-20261204-0101"
    _, salida, llamadas, _ = host(bloque_fijo, EXISTE=existe)
    assert not [li for li in llamadas if li.startswith("tag ")]
    assert "no se sobrescribe" in salida


def test_sin_imagen_previa_no_se_etiqueta_nada(host):
    bloque = _bloque("### 1.5", ":rollback-")
    _, _, llamadas, _ = host(bloque, EXISTE="")
    assert not [li for li in llamadas if li.startswith("tag ")]


def test_el_respaldo_bueno_queda_con_la_revision_en_el_nombre(host, tmp_path):
    bloque = _bloque("### 1.5", "pg_dump -Fc")
    codigo, salida, _, _ = host(bloque, en_el_repo=True)
    assert codigo == 0
    (respaldo,) = (tmp_path / "oip" / "respaldos").iterdir()
    assert re.fullmatch(r"oip-\d{8}-\d{4}-antes-0005_tab12_por_observacion\.dump", respaldo.name)
    assert respaldo.read_text(encoding="utf-8") == "volcado"
    assert "no migrar" not in salida


@pytest.mark.parametrize("caso", [{"FALLA": "pg_dump"}, {"VACIO": "1"}])
def test_un_respaldo_fallido_o_vacio_se_borra_y_avisa_no_migrar(host, tmp_path, caso):
    bloque = _bloque("### 1.5", "pg_dump -Fc")
    _, salida, _, _ = host(bloque, en_el_repo=True, **caso)
    assert "no migrar" in salida
    assert list((tmp_path / "oip" / "respaldos").iterdir()) == []


# --- §1.10: la comparación decide (DEC-300, DEC-301) ------------------------------------------


def test_una_diferencia_en_la_comparacion_detiene_la_prueba_y_no_borra_las_bases(host):
    definiciones = _bloque("### 1.10", "restaurar() {")
    prueba = _bloque("### 1.10", "for b in oip_poc oip_restaurada")
    _, salida, llamadas, _ = host(f"{definiciones}\n{prueba}", DISTINTA="oip_restaurada")
    assert "pg_restore: 0" in salida
    assert "< tabla|1" in salida and "> tabla|2" in salida  # el diff se ve
    assert "prueba de restauración: 1" in salida
    assert not [li for li in llamadas if "dropdb" in li]


def test_la_prueba_sin_las_definiciones_no_hace_nada_peligroso(host):
    """Si la sesión no tiene ``restaurar`` ni ``V`` (otra terminal), ``set -u`` y ``set -e``
    detienen la prueba sin borrar nada."""
    prueba = _bloque("### 1.10", "for b in oip oip_respaldo")
    prueba = prueba.replace("~/oip/respaldos/ARCHIVO.dump", "~/oip/respaldos/x.dump")
    _, salida, llamadas, _ = host(prueba)
    assert "prueba del respaldo: 1" in salida or "prueba del respaldo: 127" in salida
    assert not [li for li in llamadas if "dropdb" in li or "createdb" in li]


def test_la_vuelta_atras_con_el_marcador_sin_reemplazar_no_toca_oip(host):
    """DEC-316 (C): ``f=~/oip/respaldos/ARCHIVO.dump`` sin reemplazar es un archivo que no
    existe: la redirección de ``pg_restore --list`` falla, así que ``oip`` no se borra."""
    definiciones = _bloque("### 1.10", "restaurar() {")
    real = _bloque("### 1.10", "dropdb falló")
    assert "f=~/oip/respaldos/ARCHIVO.dump" in real
    _, salida, llamadas, _ = host(f"{definiciones}\n{real}")
    assert "oip no se toca" in salida
    assert not [li for li in llamadas if "dropdb" in li or "createdb" in li]


def test_la_prueba_de_restauracion_deja_los_respaldos_como_estaban(host, tmp_path):
    """DEC-316 (E): el volcado de ``oip_poc`` va al directorio temporal y se borra al final;
    ``~/oip/respaldos/`` queda vacío y ``XDG_RUNTIME_DIR`` también."""
    definiciones = _bloque("### 1.10", "restaurar() {")
    prueba = _bloque("### 1.10", "for b in oip_poc oip_restaurada")
    _, salida, llamadas, _ = host(f"{definiciones}\n{prueba}")
    assert "prueba de restauración: 0" in salida
    assert any("pg_dump -Fc -U oip -d oip_poc" in li for li in llamadas)
    assert list((tmp_path / "oip" / "respaldos").iterdir()) == []
    assert list((tmp_path / "run").iterdir()) == []


# --- §1.11: evidencia con número de líneas (DEC-301) ------------------------------------------


def test_la_evidencia_de_secretos_con_journal_vacio_da_0_lineas(host):
    bloque = _bloque("### 1.11", "grep -cF")
    _, salida, llamadas, _ = host(bloque, JOURNAL="")
    numeros = [li.strip() for li in salida.splitlines() if li.strip().isdigit()]
    # history: 2 líneas y 0 coincidencias; journal: 0 líneas y 0 coincidencias.
    assert numeros == ["2", "0", "0", "0"]
    assert not [li for li in llamadas if SECRETO in li]


def test_la_evidencia_de_secretos_encuentra_el_secreto_en_el_journal(host):
    bloque = _bloque("### 1.11", "grep -cF")
    journal = f"arranque\nconexion con {SECRETO}\nlisto"
    _, salida, llamadas, _ = host(bloque, JOURNAL=journal)
    numeros = [li.strip() for li in salida.splitlines() if li.strip().isdigit()]
    assert numeros == ["2", "0", "3", "1"]
    assert not [li for li in llamadas if SECRETO in li]


# --- §1.10 configuración (DEC-299) -------------------------------------------------------------


def test_los_sed_de_la_prueba_de_configuracion_cambian_solo_el_version(tmp_path):
    bloque = _bloque("### 1.10", "oip_config_poc")
    seds = re.findall(r"^\s*(sed .*?) config/oip-config\.yaml > \"\$c/(\S+)\"$", bloque, re.M)
    assert [nombre for _, nombre in seds] == ["v2.yaml", "v1-de-nuevo.yaml"]
    original = cargar_configuracion_texto(
        (RAIZ / "config" / "oip-config.yaml").read_text(encoding="utf-8")
    )
    sin_version_original = yaml.safe_load(
        (RAIZ / "config" / "oip-config.yaml").read_text(encoding="utf-8")
    )
    sin_version_original.pop("version")
    versiones = []
    for sed, nombre in seds:
        subprocess.run(  # noqa: S603
            ["bash", "-c", f"{sed} config/oip-config.yaml > '{tmp_path / nombre}'"],  # noqa: S607
            cwd=RAIZ,
            check=True,
            timeout=30,
        )
        nueva = cargar_configuracion_texto((tmp_path / nombre).read_text(encoding="utf-8"))
        assert nueva.sha256 != original.sha256
        datos = yaml.safe_load((tmp_path / nombre).read_text(encoding="utf-8"))
        datos.pop("version")
        assert datos == sin_version_original
        versiones.append(nueva.version)
    assert versiones == ["2000-01-01.2", "2000-01-01.3"]
    assert original.version not in versiones


# --- DEC-312 y DEC-302 ------------------------------------------------------------------------


@pytest.mark.skipif(shutil.which("git") is None, reason="sin git")
def test_un_checkout_con_autocrlf_deja_lf_en_container_y_sh(tmp_path):
    """Lo que pasó en T23-1 (DEC-312): un clon de Windows con ``core.autocrlf=true``. Con el
    ``.gitattributes`` del repo, ``*.container`` y ``*.sh`` salen con LF, y también ``*.network``,
    ``*.volume`` y ``.githooks/commit-msg`` (DEC-315); un archivo sin regla sale con CRLF
    (muestra que la regla es la que protege)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    archivos = [
        ".gitattributes",
        "deploy/quadlet/oip-db.container",
        "deploy/quadlet/oip-migraciones.container",
        "deploy/oip-contenedor.sh",
        "scripts/check-egress.sh",
        # DEC-315
        "deploy/quadlet/oip-core.network",
        "deploy/quadlet/oip-db-datos.volume",
        ".githooks/commit-msg",
    ]
    for archivo in archivos:
        (repo / archivo).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(RAIZ / archivo, repo / archivo)
    (repo / "sin-regla.txt").write_text("a\nb\n", encoding="utf-8")

    def git(*args: str) -> None:
        subprocess.run(  # noqa: S603
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],  # noqa: S607
            cwd=repo,
            check=True,
            capture_output=True,
            timeout=30,
        )

    git("init", "-q")
    git("config", "core.autocrlf", "false")
    git("config", "core.hooksPath", "/dev/null")
    git("add", "-A")
    git("commit", "-q", "-m", "x")
    git("config", "core.autocrlf", "true")
    git("config", "core.eol", "crlf")
    for archivo in [*archivos[1:], "sin-regla.txt"]:
        (repo / archivo).unlink()
    git("checkout", "--", ".")
    for archivo in archivos[1:]:
        assert b"\r\n" not in (repo / archivo).read_bytes(), archivo
    assert b"\r\n" in (repo / "sin-regla.txt").read_bytes()
    assert os.access(repo / "deploy/oip-contenedor.sh", os.R_OK)
    assert stat.S_ISREG((repo / "deploy/oip-contenedor.sh").stat().st_mode)


def test_oip_migraciones_sigue_con_wants_y_after_hacia_oip_db():
    unidad = (RAIZ / "deploy" / "quadlet" / "oip-migraciones.container").read_text(encoding="utf-8")
    directivas = [li for li in unidad.splitlines() if li and not li.startswith("#")]
    assert "Wants=oip-db.service" in directivas
    assert "After=oip-db.service" in directivas
    for prohibida in ("Requires=", "Requisite=", "BindsTo=", "PartOf="):
        assert not [li for li in directivas if li.startswith(prohibida)], prohibida
