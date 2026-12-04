"""Pruebas independientes de ``oip-tester`` para T33 (limpieza de H10: DEC-315, DEC-316,
DEC-319, DEC-320 y DEC-323; CMP-23, CTR-06, RNF-8, RNF-10). Escenarios B4, B9 (b) y B19, en
regresión.

Escritas desde el REQ-2026-0001 (B4, B9 (b), B19, §5 Impuesto) y el texto de las DEC, no desde
el código. Lo que las pruebas del developer no cubren:

- §1.8 del runbook: el ``trap`` borra el ``PGPASSFILE`` también con **Ctrl-C** (SIGINT a todo
  el grupo de procesos, como lo manda la terminal), tanto si ``pytest`` muere por la señal
  como si la atrapa y sale con 2 (lo que hace el pytest real);
- todos los bloques ``bash`` del runbook se leen con ``bash -n``, y cada ``<`` de un comando es
  una de las formas permitidas (``<(``, ``<<`` o ``< "$...``): ningún marcador ``<...>``;
- §1.7: un paso que falla **a la mitad** detiene las cargas que siguen;
- §1.10: la prueba del respaldo con ``ARCHIVO`` sin cambiar no crea ni borra ninguna base;
- ``.gitattributes``: **cada** archivo de ``deploy/quadlet/`` y ``.githooks/`` (no una lista
  fija) queda con ``eol=lf``;
- DEC-320 (3) y DEC-323: entre la configuración de producción de ``main`` (antes de T33) y la
  de esta rama solo cambian ``version`` y la ``source`` y la ``effective_date`` del PO Box;
- B4 completo con el renglón del PO Box de producción (y el respaldo a otra tasa);
- B19 contra PostgreSQL: la fila ``DESCARTADA`` con ``chosen_channel`` (como antes de T31) se
  lee nula, recalcula igual y la vista ``reporting.evaluaciones`` del demo la muestra nula.

Fixtures sintéticos (comercios de example.com, secreto sintético); sin red; instantes fijos.
Las pruebas con ``integracion`` se saltan sin ``OIP_TEST_DATABASE_URL`` (DEC-233).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

import test_t13_canales as t13
import test_t22_tester as t22
from oip.catalogos import Canal, EstadoCanal, Marca, Motivo, Nivel, Resultado
from oip.dinero import formatear_porcentaje
from oip.evaluacion import motor
from oip.persistencia.ensamblador import recalcular
from test_t22_tester import repo_postgres  # noqa: F401 - fixture de integración

D = Decimal
RAIZ = Path(__file__).resolve().parent.parent
RUNBOOK = RAIZ / "docs" / "operacion" / "runbook.md"
PRODUCCION = RAIZ / "config" / "oip-config.yaml"
REPORTING = RAIZ / "demo" / "sql" / "reporting.sql"
DESDE_EL_CLON = "cd ~/oip-pruebas"
SECRETO = "s3cr3t0T33sintetic0noesreal0123456789"  # sintético
#: Base de la rama de T33 en ``main`` (config de producción antes de DEC-323).
BASE_MAIN = "f76dc93e5053ca787e7b695120b200b5c507dd17"

sin_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="sin bash")
sin_git = pytest.mark.skipif(shutil.which("git") is None, reason="sin git")


# =========================================================================================
# Runbook: utilidades
# =========================================================================================


def _texto() -> str:
    return RUNBOOK.read_text(encoding="utf-8")


def _seccion(titulo: str) -> str:
    texto = _texto()
    inicio = texto.index(titulo)
    resto = texto[inicio + len(titulo) :]
    siguiente = re.search(r"^#{2,3} ", resto, re.MULTILINE)
    fin = len(texto) if siguiente is None else inicio + len(titulo) + siguiente.start()
    return texto[inicio:fin]


def _bloques(texto: str) -> list[str]:
    return [
        "\n".join(linea[len(sangria) :] for linea in cuerpo.splitlines())
        for sangria, cuerpo in re.findall(r"^( *)```bash\n(.*?)^ *```", texto, re.M | re.S)
    ]


def _bloque(seccion: str, marca: str) -> str:
    (bloque,) = [b for b in _bloques(_seccion(seccion)) if marca in b]
    assert bloque.splitlines()[0] == DESDE_EL_CLON
    return bloque


def _codigo(linea: str, *, sin_comillas: bool = False) -> str:
    """La parte de comando de un renglón (sin el comentario ``#`` fuera de comillas). Con
    ``sin_comillas``, el texto entre comillas simples se cambia por ``_`` (ahí ``<`` no es
    una redirección)."""
    dentro, fuera = None, []
    for caracter in linea:
        if dentro:
            if caracter == dentro:
                dentro = None
            elif sin_comillas and dentro == "'":
                fuera.append("_")
                continue
        elif caracter in "'\"":
            dentro = caracter
        elif caracter == "#" and (not fuera or fuera[-1] in " \t"):
            break
        fuera.append(caracter)
    return "".join(fuera)


# =========================================================================================
# Runbook: todos los bloques (DEC-316 C)
# =========================================================================================


@sin_bash
def test_todos_los_bloques_bash_del_runbook_se_leen_con_bash_n():
    bloques = _bloques(_texto())
    assert len(bloques) >= 10
    for bloque in bloques:
        salida = subprocess.run(  # noqa: S603
            ["bash", "-n"],  # noqa: S607
            input=bloque,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        assert salida.returncode == 0, (salida.stderr, bloque[:200])


def test_cada_menor_que_de_un_comando_es_una_forma_permitida():
    """DEC-316 (C): en un comando, ``<`` solo como sustitución ``<(``, here-doc ``<<`` o
    redirección desde una variable entre comillas ``< "$x"``. Un marcador ``<archivo>`` (o
    ``<base>``, ``<fecha>``) sería una redirección desde un archivo que no existe."""
    permitidas = re.compile(r'<\(|<<|< "\$')
    for bloque in _bloques(_texto()):
        for linea in bloque.splitlines():
            codigo = _codigo(linea, sin_comillas=True)
            for m in re.finditer(r"<", codigo):
                resto = codigo[m.start() :]
                previo = codigo[m.start() - 1] if m.start() else ""
                if previo == "<":  # segunda mitad de ``<<``
                    continue
                assert permitidas.match(resto), linea


def test_ningun_marcador_entre_angulos_en_codigo_ni_quedan_los_respaldos_de_prueba():
    texto = _texto()
    for bloque in _bloques(texto):
        for linea in bloque.splitlines():
            assert not re.search(r"<[a-záéíóúñ_ ]+>", _codigo(linea)), linea
            # DEC-316 (E): ningún volcado de prueba en ~/oip/respaldos/.
            if "respaldos/" in _codigo(linea):
                assert "prueba" not in _codigo(linea), linea
    assert texto.count("ARCHIVO.dump") >= 2


# =========================================================================================
# Runbook: host falso (bash con podman y pytest falsos)
# =========================================================================================

_PODMAN = r"""#!/bin/sh
printf '%s\n' "$*" >> "$REGISTRO"
if [ -n "$FALLA" ]; then
    case "$*" in *"$FALLA"*) exit 1 ;; esac
fi
case "$*" in
    *"secret inspect --showsecret"*) printf '%s' "$SECRETO_FALSO" ;;
    *pg_dump*) printf 'volcado' ;;
    *"pg_restore --list"*) cat > /dev/null || exit 1 ;;
    *-Atx*) printf 'tabla|1\n' ;;
esac
exit 0
"""

#: pytest falso de §1.8. MODO=muere: Ctrl-C al grupo y muere por SIGINT. MODO=atrapa: Ctrl-C
#: al grupo, lo atrapa y sale con 2 (como el pytest real con KeyboardInterrupt).
_PYTEST = r"""#!/bin/sh
if [ "$(cat "$PGPASSFILE")" = "127.0.0.1:5432:oip_test:oip:$SECRETO_FALSO" ]; then
  echo "visto=ok" >> "$REGISTRO_PYTEST"
fi
case "$MODO" in
  muere) kill -INT 0; sleep 2; exit 0 ;;
  atrapa) trap 'echo atrapado >> "$REGISTRO_PYTEST"; exit 2' INT; kill -INT 0; sleep 2; exit 0 ;;
esac
exit "${CODIGO_PYTEST:-0}"
"""


@pytest.fixture
def host(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "podman").write_text(_PODMAN, encoding="utf-8")
    (bin_dir / "podman").chmod(0o755)
    clon = tmp_path / "clon"
    (clon / ".venv" / "bin").mkdir(parents=True)
    (clon / ".venv" / "bin" / "pytest").write_text(_PYTEST, encoding="utf-8")
    (clon / ".venv" / "bin" / "pytest").chmod(0o755)
    (tmp_path / "oip" / "respaldos").mkdir(parents=True)
    (tmp_path / "run").mkdir(mode=0o700)
    registro = tmp_path / "podman.txt"
    registro_pytest = tmp_path / "pytest.txt"

    def correr(
        bloque: str, *, en_el_repo: bool = False, **extra: str
    ) -> tuple[str, list[str], list[str]]:
        guion = bloque.replace(DESDE_EL_CLON, f"cd '{RAIZ if en_el_repo else clon}'")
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
        # Sesión propia: ``kill -INT 0`` del pytest falso llega solo a este grupo de procesos,
        # como el Ctrl-C de una terminal llega al trabajo en primer plano.
        proceso = subprocess.Popen(  # noqa: S603
            ["bash", "-c", guion],  # noqa: S607
            env=entorno,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        salida, _ = proceso.communicate(timeout=60)
        return (
            salida,
            registro.read_text(encoding="utf-8").splitlines(),
            registro_pytest.read_text(encoding="utf-8").splitlines(),
        )

    return correr


def _con_el_secreto(raiz: Path) -> list[Path]:
    return [r for r in raiz.rglob("*") if r.is_file() and SECRETO.encode() in r.read_bytes()]


@sin_bash
@pytest.mark.parametrize("modo", ["muere", "atrapa"])
def test_ctrl_c_durante_pytest_no_deja_el_pgpassfile(host, tmp_path, modo):
    """DEC-316 (B): "también si ``pytest`` falla o se interrumpe con Ctrl-C". La terminal manda
    SIGINT a todo el grupo; el ``trap ... EXIT`` del subshell borra el archivo en los dos
    casos: ``pytest`` muere por la señal o la atrapa y sale con 2."""
    bloque = _bloque("### 1.8", "pytest -m integracion")
    salida, llamadas, visto = host(bloque, MODO=modo)
    assert visto[0] == "visto=ok"  # el archivo existía, con la línea de libpq, mientras corría
    assert list((tmp_path / "run").iterdir()) == []
    assert _con_el_secreto(tmp_path) == []
    assert SECRETO not in salida
    if modo == "atrapa":
        # pytest atrapó la señal y salió con 2: el subshell sigue, tira oip_test y sale con 2.
        assert "atrapado" in visto
        assert llamadas[-1] == "exec oip-db dropdb -U oip oip_test"
        assert "pruebas de integración: 2" in salida


@sin_bash
def test_pgpassfile_y_codigo_de_pytest_cuando_createdb_falla(host, tmp_path):
    """Sin ``set -e`` en §1.8 (lectura del developer): si ``createdb oip_test`` falla, pytest
    corre igual (fallará al conectarse), ``dropdb`` se intenta y el archivo se borra."""
    bloque = _bloque("### 1.8", "pytest -m integracion")
    salida, llamadas, _ = host(bloque, FALLA="createdb", CODIGO_PYTEST="1")
    assert "pruebas de integración: 1" in salida
    assert list((tmp_path / "run").iterdir()) == []
    assert _con_el_secreto(tmp_path) == []
    assert llamadas[-1] == "exec oip-db dropdb -U oip oip_test"


@sin_bash
@pytest.mark.parametrize(
    ("falla", "corridas"),
    [
        pytest.param("upgrade head", 1, id="falla-alembic"),
        pytest.param("config cargar", 2, id="falla-config"),
        pytest.param("b34a.jsonl", 3, id="falla-primera-carga"),
    ],
)
def test_la_carga_sintetica_se_detiene_en_el_paso_que_falla(host, falla, corridas):
    """DEC-316 (A): con ``set -euo pipefail``, un paso que falla a la mitad de §1.7 no deja
    correr los que siguen (el ``podman run`` del contenedor falla con ese paso)."""
    bloque = _bloque("### 1.7", "oip cargar /datos/b34a.jsonl")
    salida, llamadas, _ = host(bloque, en_el_repo=True, FALLA=falla)
    assert "carga sintética: 1" in salida
    runs = [li for li in llamadas if li.startswith("run ")]
    assert len(runs) == corridas
    assert falla in runs[-1]


@sin_bash
def test_la_prueba_del_respaldo_con_archivo_sin_cambiar_no_crea_ni_borra_bases(host, tmp_path):
    """DEC-316 (C): si ``ARCHIVO`` se queda sin cambiar, ``restaurar`` falla en ``test -s`` y el
    subshell se detiene sin ``createdb`` ni ``dropdb``; el temporal queda vacío."""
    definiciones = _bloque("### 1.10", "restaurar() {")
    prueba = _bloque("### 1.10", "for b in oip oip_respaldo")
    assert "f=~/oip/respaldos/ARCHIVO.dump" in prueba
    salida, llamadas, _ = host(f"{definiciones}\n{prueba}")
    assert "prueba del respaldo: 1" in salida
    assert "no existe o está vacío" in salida
    assert not [li for li in llamadas if "createdb" in li or "dropdb" in li]
    for temporal in (tmp_path / "run").iterdir():
        assert list(temporal.iterdir()) == []


@sin_bash
def test_la_prueba_de_restauracion_con_fallo_deja_el_volcado_solo_en_el_temporal(host, tmp_path):
    """DEC-316 (E), camino de error: si la comparación se corta, el volcado de prueba queda en
    el directorio temporal (``$XDG_RUNTIME_DIR``), nunca en ``~/oip/respaldos/``."""
    definiciones = _bloque("### 1.10", "restaurar() {")
    prueba = _bloque("### 1.10", "for b in oip_poc oip_restaurada")
    salida, _, _ = host(f"{definiciones}\n{prueba}", FALLA="-d oip_restaurada -v")
    assert "prueba de restauración: 1" in salida
    assert list((tmp_path / "oip" / "respaldos").iterdir()) == []
    (temporal,) = (tmp_path / "run").iterdir()
    assert (temporal / "oip_poc-prueba.dump").read_text(encoding="utf-8") == "volcado"


# =========================================================================================
# .gitattributes (DEC-315)
# =========================================================================================


@sin_git
def test_cada_archivo_de_quadlet_y_githooks_queda_con_eol_lf():
    """No una lista fija: todo lo que hay en ``deploy/quadlet/`` y ``.githooks/`` (lo que §1.4
    paso 6 copia o ``file`` revisa) tiene ``eol: lf``."""
    archivos = sorted(
        str(p.relative_to(RAIZ))
        for d in ("deploy/quadlet", ".githooks")
        for p in (RAIZ / d).iterdir()
        if p.is_file()
    )
    assert any(a.endswith(".network") for a in archivos)
    assert any(a.endswith(".volume") for a in archivos)
    assert ".githooks/commit-msg" in archivos
    salida = subprocess.run(  # noqa: S603
        ["git", "check-attr", "eol", "text", "--", *archivos],  # noqa: S607
        cwd=RAIZ,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    for archivo in archivos:
        assert f"{archivo}: eol: lf" in salida, archivo
        assert f"{archivo}: text: set" in salida, archivo


# =========================================================================================
# Configuración de producción (DEC-320 (3), DEC-323)
# =========================================================================================


def _diferencias(a, b, ruta=""):
    if isinstance(a, dict) and isinstance(b, dict):
        claves = sorted(set(a) | set(b), key=str)
        return [d for k in claves for d in _diferencias(a.get(k), b.get(k), f"{ruta}/{k}")]
    return [] if a == b else [ruta]


@sin_git
def test_entre_main_y_t33_solo_cambian_version_y_fuente_y_vigencia_del_po_box():
    salida = subprocess.run(  # noqa: S603
        ["git", "show", f"{BASE_MAIN}:config/oip-config.yaml"],  # noqa: S607
        cwd=RAIZ,
        capture_output=True,
        text=True,
        check=False,
    )
    if salida.returncode != 0:
        pytest.skip("clon sin la historia de main (checkout superficial)")
    antes = yaml.safe_load(salida.stdout)
    ahora = yaml.safe_load(PRODUCCION.read_text(encoding="utf-8"))
    assert _diferencias(antes, ahora) == [
        "/taxes/locations/po_box_san_diego/effective_date",
        "/taxes/locations/po_box_san_diego/source",
        "/version",
    ]
    po_box = ahora["taxes"]["locations"]["po_box_san_diego"]
    assert po_box["source"] == "CDTFA (CP 92174, San Diego: 7.25% estatal + 0.50% TransNet)"
    assert str(po_box["effective_date"]) == "2026-01-01"
    assert str(po_box["rate_pct"]) == "7.75"
    # TAB-01: version nueva, formato AAAA-MM-DD.n, posterior a la de main.
    assert antes["version"] == "2026-12-04.1" and ahora["version"] == "2026-12-04.2"


def _renglon_po_box_de_produccion() -> str:
    (renglon,) = [
        li
        for li in PRODUCCION.read_text(encoding="utf-8").splitlines()
        if li.startswith("    po_box_san_diego:")
    ]
    return renglon + "\n"


@pytest.mark.scenario("B4")
@pytest.mark.parametrize("respaldo", ["7.75", "9"])
def test_b4_completo_con_el_po_box_de_produccion(respaldo):
    """REQ B4 con el renglón ``po_box_san_diego`` de producción (fuente CDTFA, vigencia
    2026-01-01) y el respaldo a 7.75% o 9%: real 70.0%, Buena oferta, impuesto $2.09 → $29.09,
    Amazon cerrado (no vendible y material peligroso), local $49.50, neto $10.91 (37.5%),
    castigo $0, 2 unidades, rendimiento 37.5% → Recomendable, venta local."""
    config = t13._config(
        t13._listas(productos_peligrosos="[{brand: MarcaPerfume, model: PF-1}]"),
        (t13._RENGLON_PO_BOX, _renglon_po_box_de_produccion()),
        ("  fallback_rate_pct: 7.75\n", f"  fallback_rate_pct: {respaldo}\n"),
    )
    po_box = config.contenido.taxes.locations["po_box_san_diego"]
    assert po_box.source.startswith("CDTFA (CP 92174")
    registro = motor.evaluar(t13._contexto_b4(configuracion=config))

    assert formatear_porcentaje(registro.descuento_real) == "70.0 %"
    assert registro.costo_compra == D("29.09")
    amazon = t13._canal(registro, Canal.AMAZON)
    assert amazon.estado is EstadoCanal.CERRADO
    assert Marca.MATERIAL_PELIGROSO.value in amazon.marcas
    assert Marca.MATERIAL_PELIGROSO.value not in registro.marcas  # DEC-267, DEC-320 (1)
    local = t13._canal(registro, Canal.LOCAL)
    assert (local.precio_venta, local.margen_neto, local.castigo) == (
        D("49.50"),
        D("10.91"),
        D("0.00"),
    )
    assert formatear_porcentaje(local.margen_neto_pct) == "37.5 %"
    assert local.unidades == 2
    assert formatear_porcentaje(local.rendimiento_mensual_pct) == "37.5 %"
    assert local.nivel is Nivel.RECOMENDABLE
    assert registro.resultado is Resultado.NIVEL_ASIGNADO
    assert registro.canal_elegido is Canal.LOCAL


# =========================================================================================
# B9 (b) en regresión
# =========================================================================================


@pytest.mark.scenario("B9 (b)")
def test_b9_b_sigue_perdiendo_el_nivel_y_sale_ya_no_recomendado():
    """REQ B9 (b): B1 abierta y avisada; la ficha de Amazon a $60 → mercado hoy $60; Amazon
    neto $3.75 (12.0%), ajustado $1.65 (5.3%); local $45.90, neto $5.15 (16.5%); ``SIN_NIVEL``
    y "ya no recomendado"."""
    c = t22.Carga()
    anterior, _ = t22._abrir_b1(c)
    assert anterior.nivel_aviso is Nivel.MUY_RECOMENDABLE
    (nueva,) = c.reevaluaciones(c.cargar("b9b.jsonl", t22._ficha_b9_b(), en=t22.T1))
    assert nueva.referencias.precio_mercado_hoy == D("60")
    amazon, local = t22._canal(nueva, Canal.AMAZON), t22._canal(nueva, Canal.LOCAL)
    assert (amazon.margen_neto, formatear_porcentaje(amazon.margen_neto_pct)) == (
        D("3.75"),
        "12.0 %",
    )
    assert (amazon.margen_ajustado, formatear_porcentaje(amazon.margen_ajustado_pct)) == (
        D("1.65"),
        "5.3 %",
    )
    assert (local.precio_venta, local.margen_neto) == (D("45.90"), D("5.15"))
    assert formatear_porcentaje(local.margen_neto_pct) == "16.5 %"
    assert nueva.resultado is Resultado.SIN_NIVEL
    assert nueva.ya_no_recomendado is True
    assert recalcular(c.repo, nueva.id).coincide is True


# =========================================================================================
# B19 contra PostgreSQL: fila de antes de T31 (CTR-06, DEC-319) y la vista del demo
# =========================================================================================


def _vistas_del_demo() -> str:
    """Las funciones y vistas de ``reporting.sql``, sin el rol, los permisos ni el
    ``\\set`` de psql (se corren dentro de una transacción que se deshace)."""
    texto = REPORTING.read_text(encoding="utf-8")
    inicio = texto.index("DROP SCHEMA IF EXISTS reporting CASCADE;")
    fin = texto.index("-- --- Permisos")
    return texto[inicio:fin]


@pytest.mark.integracion
@pytest.mark.scenario("B19")
@pytest.mark.parametrize("canal", list(Canal))
def test_b19_fila_vieja_con_canal_en_postgres_se_lee_nula_y_la_vista_la_muestra_nula(
    repo_postgres,  # noqa: F811 - fixture importada
    canal,
):
    from sqlalchemy import text

    lista = f"{{brand: {t22.SIERRA['brand']}, model: {t22.SIERRA['model']}}}"
    c = t22.Carga(t22._config_restringida("avoid_always", lista), repo=repo_postgres)
    c.cargar("b19.jsonl", *t22._historial_b1(), t22._oferta_b1(), en=t22.T0)
    id_obs = c.id_obs(t22._oferta_b1())
    motor_db = repo_postgres._motor  # noqa: SLF001 - lectura de prueba
    with motor_db.begin() as conexion:
        id_eval, resultado, elegido = conexion.execute(
            text(
                "SELECT id, result, chosen_channel FROM evaluation WHERE offer_observation_id = :o"
            ),
            {"o": id_obs},
        ).one()
        assert (resultado, elegido) == ("DESCARTADA", None)
        # La fila como la guardaba el motor antes de T31 (DEC-306).
        conexion.execute(
            text("UPDATE evaluation SET chosen_channel = :c WHERE id = :i"),
            {"c": canal.value, "i": id_eval},
        )

    leido = c.repo.leer_evaluacion(id_eval)
    assert leido.resultado is Resultado.DESCARTADA
    assert leido.motivo_principal is Motivo.EVITAR
    assert leido.canal_elegido is None
    assert recalcular(c.repo, id_eval).coincide is True

    with motor_db.connect() as conexion:
        assert (
            conexion.execute(
                text("SELECT chosen_channel FROM evaluation WHERE id = :i"), {"i": id_eval}
            ).scalar_one()
            == canal.value
        )  # la fila no se reescribe
    with motor_db.connect() as conexion:
        transaccion = conexion.begin()
        try:
            # Sin parámetros, psycopg no interpreta los "%" del SQL del demo.
            conexion.connection.driver_connection.execute(_vistas_del_demo())
            # Las otras evaluaciones de la carga (el historial) no tienen nada que ver.
            consulta = text(
                'SELECT "Resultado", count(*), count("Canal elegido") '
                "FROM reporting.evaluaciones GROUP BY 1"
            )
            antes = {r: (n, con) for r, n, con in conexion.execute(consulta)}
            # Control: la misma fila con SIN_NIVEL sí muestra el canal.
            conexion.execute(
                text("UPDATE evaluation SET result = 'SIN_NIVEL' WHERE id = :i"),
                {"i": id_eval},
            )
            despues = {r: (n, con) for r, n, con in conexion.execute(consulta)}
        finally:
            transaccion.rollback()
    # Las descartadas de la carga (todas por EVITAR, también la de B19 con canal): ninguna
    # muestra canal elegido en la vista.
    descartadas, con_canal = antes["Descartada"]
    assert descartadas >= 1 and con_canal == 0
    assert despues.get("Descartada", (0, 0)) == (descartadas - 1, 0)
    n, con = antes.get("Sin nivel", (0, 0))
    assert despues["Sin nivel"] == (n + 1, con + 1)
