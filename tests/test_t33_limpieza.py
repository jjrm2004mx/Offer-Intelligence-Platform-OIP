"""Pruebas del developer para T33: limpieza de H10 (DEC-315, DEC-316, DEC-319, DEC-320 y
DEC-323; CMP-23, CTR-06, RNF-8, RNF-10). Escenarios B4, B9 (b) y B19, en regresión.

Lo que toca el runbook y ``.gitattributes`` (DEC-315, DEC-316) se prueba en
``test_t23_despliegue.py``, ``test_t23_tester.py`` y ``test_t29_tester.py``. Aquí:

- DEC-316 (D): ``design.md`` (Migration Plan, punto 2) dice ``:rollback-<fecha>-<hora>``.
- DEC-319: CTR-06 escribe la segunda excepción (``chosen_channel`` fuera de ``NIVEL_ASIGNADO``
  y ``SIN_NIVEL`` se lee nulo) y la vista ``reporting.evaluaciones`` del demo lo muestra igual.
- DEC-320: B4 base vuelve a comprobar ``MATERIAL PELIGROSO`` fuera de ``registro.marcas``;
  ninguna prueba queda con el marcador de B9 a secas; los comentarios de ``taxes`` ya no dicen
  que el PO Box usa el respaldo.
- DEC-323: ``po_box_san_diego`` con su fuente de la CDTFA y su vigencia, la ``version`` nueva, y
  B4 sigue dando $2.09 y $29.09 con la configuración de producción.

Fixtures sintéticos (comercios de example.com); sin red, sin reloj real.
"""

from __future__ import annotations

import ast
import datetime as dt
import re
from decimal import Decimal
from pathlib import Path

import pytest

import test_t13_canales as t13
import test_t22_reevaluacion as t22
import test_t31_canal_nivel_estado as t31
from oip.catalogos import Canal, Marca, Resultado
from oip.configuracion import cargar_configuracion, cargar_configuracion_texto
from oip.evaluacion import canales, motor
from oip.persistencia.ensamblador import recalcular

D = Decimal
RAIZ = Path(__file__).resolve().parents[1]
PRODUCCION = RAIZ / "config" / "oip-config.yaml"
DESIGN = RAIZ / "openspec" / "changes" / "req-2026-0001-b-evaluacion" / "design.md"
REPORTING = RAIZ / "demo" / "sql" / "reporting.sql"
PO_BOX = "po_box_san_diego"
#: La ``version`` de producción antes de DEC-323 (T32): la nueva no puede repetirla (TAB-01).
VERSION_ANTERIOR = "2026-12-04.1"


def _design() -> str:
    return DESIGN.read_text(encoding="utf-8")


def _fila(clave: str) -> str:
    filas = [r for r in _design().splitlines() if r.startswith(f"| {clave} ")]
    assert len(filas) == 1, clave
    return filas[0]


# =========================================================================================
# DEC-316 (D): design.md, Migration Plan punto 2
# =========================================================================================


def test_design_migration_plan_dice_rollback_con_fecha_y_hora():
    design = _design()
    plan = design[design.index("## Migration Plan") : design.index("## Open Questions")]
    (punto_2,) = [r for r in plan.splitlines() if r.startswith("2. ")]
    assert "`:rollback-<fecha>-<hora>`" in punto_2
    assert "`:rollback-<fecha>`" not in plan


# =========================================================================================
# DEC-319: CTR-06, segunda excepción, y la vista del demo (B19 en regresión)
# =========================================================================================


def test_ctr06_escribe_la_segunda_excepcion_del_canal_elegido():
    fila = _fila("CTR-06")
    inicio = fila.index("**Segunda excepción (DEC-314, DEC-319):**")
    excepcion = fila[inicio:]
    assert "`chosen_channel`" in excepcion
    assert "fuera de `NIVEL_ASIGNADO` y `SIN_NIVEL`" in excepcion
    assert "se lee nula" in excepcion and "no se reescribe" in excepcion
    assert "parte A" in excepcion  # el CHECK en la base no es de esta parte (§10)
    # §10 punto 6 ya no la deja "a confirmar en G4": remite a CTR-06.
    design = _design()
    punto_6 = design[design.index("6. **Nivel del aviso:**") :].split("\n", 1)[0]
    assert "a confirmar en G4" not in punto_6
    assert "segunda excepción de CTR-06, DEC-319" in punto_6


@pytest.mark.scenario("B19")
@pytest.mark.parametrize("canal", list(Canal))
def test_b19_guardada_antes_de_t31_con_canal_se_lee_como_dice_ctr06(canal):
    """REQ B19 (regresión), lo que CTR-06 escribe ahora: la fila `DESCARTADA` con
    ``chosen_channel`` se lee con canal elegido nulo, recalcular coincide y la fila no cambia."""
    c, fila = t31._b19_guardado()
    fila["chosen_channel"] = canal.value
    leido = c.repo.leer_evaluacion(fila["id"])
    assert leido.resultado is Resultado.DESCARTADA
    assert leido.canal_elegido is None
    assert recalcular(c.repo, fila["id"]).coincide is True
    assert fila["chosen_channel"] == canal.value


def _vista(nombre: str) -> str:
    texto = REPORTING.read_text(encoding="utf-8")
    inicio = texto.index(f"CREATE VIEW reporting.{nombre} AS")
    return texto[inicio : texto.index(";", inicio)]


def test_la_vista_evaluaciones_muestra_el_canal_elegido_solo_con_nivel_asignado_o_sin_nivel():
    vista = _vista("evaluaciones")
    sin_comentarios = "\n".join(li.split("--", 1)[0] for li in vista.splitlines())
    columna = re.search(r"reporting\.canal\((.*?)\)\s+AS \"Canal elegido\"", sin_comentarios, re.S)
    assert columna is not None
    assert columna.group(1) == (
        "CASE WHEN e.result IN ('NIVEL_ASIGNADO','SIN_NIVEL') THEN e.chosen_channel END"
    )
    # Ningún otro uso del canal elegido sin el filtro en esa vista.
    assert sin_comentarios.count("e.chosen_channel") == 1


# =========================================================================================
# DEC-320: pruebas ajustadas y comentarios de taxes
# =========================================================================================


def _marcadores(funcion) -> list[str]:
    return [m.args[0] for m in getattr(funcion, "pytestmark", []) if m.name == "scenario"]


@pytest.mark.scenario("B4")
def test_b4_base_vuelve_a_comprobar_material_peligroso_fuera_de_la_oferta():
    """DEC-320 (1) y DEC-267: la prueba de B4 base de ``test_t13_canales.py`` lleva otra vez la
    aserción, y se cumple."""
    funcion = t13.test_b4_perfume_restringido_venta_local_recomendable
    arbol = ast.parse(Path(t13.__file__).read_text(encoding="utf-8"))
    (definicion,) = [
        n for n in ast.walk(arbol) if isinstance(n, ast.FunctionDef) and n.name == funcion.__name__
    ]
    fuente = ast.unparse(definicion)
    assert "assert Marca.MATERIAL_PELIGROSO.value not in registro.marcas" in fuente
    assert _marcadores(funcion) == ["B4"]
    registro = motor.evaluar(t13._contexto_b4())
    assert Marca.MATERIAL_PELIGROSO.value in t13._canal(registro, Canal.AMAZON).marcas
    assert Marca.MATERIAL_PELIGROSO.value not in registro.marcas
    funcion()


def test_ninguna_prueba_queda_con_el_marcador_de_b9_a_secas():
    """DEC-320 (2), como DEC-311 (1): los marcadores de B9 llevan el ID de la matriz."""
    a_secas = "scenario(" + '"B9"' + ")"
    for archivo in sorted((RAIZ / "tests").glob("*.py")):
        assert a_secas not in archivo.read_text(encoding="utf-8"), archivo.name


@pytest.mark.scenario("B9 (base)")
def test_b9_b_de_t22_lleva_el_id_de_la_matriz_y_sigue_en_verde():
    """DEC-325 (T35) precisa DEC-320 (2): la prueba de Target a $99 comprueba el último punto
    de B9 base del REQ, así que su marcador es ``B9 (base)`` (antes, ``B9 (b)``)."""
    funcion = t22.test_b9_otra_cadena_a_99_reevalua_b1_y_el_aviso_sigue_en_muy_recomendable
    assert _marcadores(funcion) == ["B9 (base)"]
    funcion()


def _bloque_taxes() -> str:
    texto = PRODUCCION.read_text(encoding="utf-8")
    inicio = texto.index("\ntaxes:")
    return texto[inicio : texto.index("\nprice_reference:", inicio)]


def test_los_comentarios_de_taxes_ya_no_dicen_que_el_po_box_usa_el_respaldo():
    taxes = _bloque_taxes()
    assert "todas usan el respaldo" not in taxes
    assert "respaldo y PO Box" not in taxes
    (respaldo,) = [li for li in taxes.splitlines() if li.startswith("  fallback_rate_pct:")]
    assert "PO Box" not in respaldo and "ubicación no cargada" in respaldo
    assert "el PO Box de San Diego tiene su propia ubicación" in taxes


def test_los_comentarios_no_cambian_ningun_valor():
    """DEC-320 (3): quitar los comentarios deja lo mismo que la carga: el renglón del respaldo
    sigue en 7.75 y las ubicaciones son solo el PO Box."""
    produccion = cargar_configuracion(PRODUCCION)
    assert produccion.contenido.taxes.fallback_rate_pct == D("7.75")
    assert set(produccion.contenido.taxes.locations) == {PO_BOX}
    assert produccion.contenido.taxes.private_sellers_exempt is True


# =========================================================================================
# DEC-323: PO Box de San Diego (CP 92174) con fuente CDTFA y vigencia; version nueva (TAB-01)
# =========================================================================================


def test_el_po_box_lleva_la_fuente_de_la_cdtfa_y_su_vigencia():
    produccion = cargar_configuracion(PRODUCCION)
    po_box = produccion.contenido.taxes.locations[PO_BOX]
    assert po_box.rate_pct == D("7.75")
    assert po_box.source == "CDTFA (CP 92174, San Diego: 7.25% estatal + 0.50% TransNet)"
    assert po_box.effective_date == dt.date(2026, 1, 1)
    # La tasa es la suma de las dos partes de la fuente (REQ §5: 7.75%).
    assert D("7.25") + D("0.50") == po_box.rate_pct


def test_la_configuracion_de_produccion_carga_con_su_version_nueva():
    produccion = cargar_configuracion(PRODUCCION)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}\.\d+", produccion.version)
    assert produccion.version != VERSION_ANTERIOR
    assert produccion.version == "2026-12-26.11"


@pytest.mark.scenario("B4")
def test_b4_con_la_configuracion_de_produccion_sigue_en_2_09_y_29_09():
    """REQ B4 (regresión): con el PO Box de producción, 27 × 7.75% = 2.0925 → $2.09 y la
    compra $29.09 (envío hacia mí $0, REQ §5). No cambia ningún cálculo (DEC-323)."""
    produccion = cargar_configuracion(PRODUCCION)
    compra = canales.costo_compra(t13._oferta_b4().observacion, produccion.contenido)
    assert (compra.impuesto, compra.total) == (D("2.09"), D("29.09"))
    # La ubicación del PO Box es la que se usa: el respaldo a 9% no cambia la compra.
    texto = PRODUCCION.read_text(encoding="utf-8")
    renglon = re.compile(r"^(  fallback_rate_pct: )7\.75\b", re.M)
    assert len(renglon.findall(texto)) == 1
    otra = cargar_configuracion_texto(renglon.sub(r"\g<1>9", texto), origen="t33")
    compra = canales.costo_compra(t13._oferta_b4().observacion, otra.contenido)
    assert (compra.impuesto, compra.total) == (D("2.09"), D("29.09"))
